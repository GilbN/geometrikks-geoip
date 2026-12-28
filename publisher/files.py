"""Download files from trusted hosts without including request URLs in errors."""

import hashlib
from dataclasses import dataclass
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from typing import IO
from urllib.error import HTTPError
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MANIFEST = "manifest-v1.json"
MANIFEST_LIMIT = 64 * 1024


@dataclass(frozen=True)
class Record:
    """The build time, archive size and SHA-256 hashes for one edition."""

    build_epoch: int
    size: int
    archive_sha256: str
    mmdb_sha256: str


type Records = dict[str, Record]


class Failure(Exception):
    """Only fixed messages and validated identifiers may reach the workflow log."""


def require(condition: object, message: str) -> None:
    """Raise Failure with a message safe for the workflow log if the check fails."""
    if not condition:
        raise Failure(message)


def digest(path: Path) -> str:
    """Return the file's SHA-256 digest as lowercase hexadecimal text."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class NoRedirect(HTTPRedirectHandler):
    """Leave each redirect to the downloader so it can check the destination."""

    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        """Decline automatic redirects so the caller can inspect the Location header."""
        return


def download(
    url: str | Request,
    path: Path,
    limit: int,
    hosts: set[str],
    token: str | None = None,
    *,
    credential_fields: tuple[str, ...] = (),
) -> None:
    """Limit the download size and check each redirect before following it.

    The caller supplies a trusted URL or an authenticated initial request.
    Follow redirects with fresh requests to allowed HTTPS hosts only.
    Reject redirects that echo the vendor token or authorization credentials.
    Use credential_fields to block additional query parameters by name.
    """
    opener = build_opener(NoRedirect)
    authorization = url.get_header("Authorization") if isinstance(url, Request) else None
    secrets = [token] if token else []
    fields = {field.lower() for field in credential_fields}
    if token:
        fields.add("token")
    if authorization:
        secrets.append(authorization.rpartition(" ")[-1])
        fields.add("authorization")
    try:
        for hop in range(6):
            try:
                response = opener.open(url, timeout=60)
            except HTTPError as error:
                with error:
                    if error.code not in (301, 302, 303, 307, 308):
                        raise Failure(f"HTTP {error.code}") from None
                    location = error.headers.get("Location")
                    if not location or hop >= 5:
                        raise Failure("invalid redirect")
                    origin = url.full_url if isinstance(url, Request) else url
                    url = urljoin(origin, location)
                    parsed = urlsplit(url)
                    require(parsed.scheme == "https" and parsed.netloc in hosts, "unexpected redirect host")
                    if fields:
                        decoded = unquote(url)
                        require(
                            all(secret not in decoded for secret in secrets)
                            and all(
                                key.lower() not in fields
                                for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
                            ),
                            "unsafe redirect",
                        )
                continue
            with response, path.open("wb") as output:
                require(response.status == 200, "incomplete response")
                while chunk := response.read(1024 * 1024):
                    require(output.tell() + len(chunk) <= limit, "download exceeds limit")
                    output.write(chunk)
                require(output.tell(), "empty response")
            return
    except (OSError, ValueError, HTTPException):
        raise Failure("download failed") from None

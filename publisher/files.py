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
    build_epoch: int
    size: int
    archive_sha256: str
    mmdb_sha256: str


type Records = dict[str, Record]


class Failure(Exception):
    """Only fixed messages and validated identifiers may reach the workflow log."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Failure(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        return None


def download(url: str, path: Path, limit: int, hosts: set[str], token: str | None = None) -> None:
    opener = build_opener(NoRedirect)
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
                    url = urljoin(url, location)
                    parsed = urlsplit(url)
                    require(parsed.scheme == "https" and parsed.netloc in hosts, "unexpected redirect host")
                    if token:
                        require(
                            token not in unquote(url)
                            and all(
                                key.lower() != "token"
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

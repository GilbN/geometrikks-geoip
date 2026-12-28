"""Download vendor and public release assets. Never include request URLs in errors."""

import os
import sys
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from archive import EDITIONS, ZIP_LIMIT, Failure, require


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, path, limit, hosts, token=None):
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
                    require(location and hop < 5, "invalid redirect")
                    url = urljoin(url, location)
                    parsed = urlsplit(url)
                    require(parsed.scheme == "https" and parsed.netloc in hosts, "unexpected redirect host")
                    if token:
                        require(token not in unquote(url) and "token=" not in unquote(parsed.query).lower(), "unsafe redirect")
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


def fetch_vendor(directory: Path):
    token = os.environ.get("IP2LOCATION_TOKEN")
    require(token, "Set the IP2LOCATION_TOKEN repository secret.")
    for key, edition in EDITIONS.items():
        target = directory / edition.filename
        query = urlencode({"token": token, "file": edition.package})
        try:
            download(
                "https://www.ip2location.com/download?" + query,
                target,
                ZIP_LIMIT,
                {"www.ip2location.com", "download.ip2location.com"},
                token,
            )
        except Failure as error:
            target.unlink(missing_ok=True)
            print(f"::warning::{key} download failed ({error})")


if __name__ == "__main__":
    try:
        fetch_vendor(Path(sys.argv[1]))
    except Failure as error:
        sys.exit(str(error))

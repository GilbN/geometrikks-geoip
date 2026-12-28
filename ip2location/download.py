"""Fetch the original IP2Location LITE archives."""

import os
import sys
from pathlib import Path
from urllib.parse import urlencode

from publisher.files import Failure, download

from .archive import EDITIONS, ZIP_LIMIT

VENDOR_HOSTS = {
    "www.ip2location.com",
    "download.ip2location.com",
    "ip2location.5d193fbd9b158504f07026ff6808d20f.r2.cloudflarestorage.com",
}


def fetch_vendor(directory: Path) -> None:
    """Download each edition independently and remove partial files after a failure."""
    token = os.environ.get("IP2LOCATION_TOKEN")
    if not token:
        raise Failure("Set the IP2LOCATION_TOKEN repository secret.")
    for key, edition in EDITIONS.items():
        target = directory / edition.filename
        query = urlencode({"token": token, "file": edition.package})
        try:
            download(
                "https://www.ip2location.com/download?" + query,
                target,
                ZIP_LIMIT,
                VENDOR_HOSTS,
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

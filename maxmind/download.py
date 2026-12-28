"""Download original GeoLite2 archives from MaxMind."""

import os
import sys
from base64 import b64encode
from pathlib import Path
from urllib.request import Request

from publisher.files import Failure, download, require

from .archive import ARCHIVE_LIMIT, EDITIONS

STORAGE_HOST = "mm-prod-geoip-databases.a2649acb697e2c09b632799562c076f2.r2.cloudflarestorage.com"


def fetch_vendor(directory: Path) -> None:
    """Authenticate only the initial requests. Remove failed downloads before publication."""
    account = os.environ.get("MAXMIND_ACCOUNT_ID", "")
    key = os.environ.get("MAXMIND_LICENSE_KEY", "")
    require(account.isascii() and account.isdecimal(), "Set MAXMIND_ACCOUNT_ID to the MaxMind account ID.")
    require(key and key.isprintable() and key == key.strip(), "Set the MAXMIND_LICENSE_KEY secret.")
    credentials = b64encode(f"{account}:{key}".encode()).decode("ascii")
    for name, database in EDITIONS.items():
        edition = database.database_type
        target = directory / f"{edition}.tar.gz"
        request = Request(f"https://download.maxmind.com/geoip/databases/{edition}/download?suffix=tar.gz")
        request.add_unredirected_header("Authorization", "Basic " + credentials)
        try:
            download(
                request,
                target,
                ARCHIVE_LIMIT,
                {STORAGE_HOST},
                key,
                credential_fields=("account_id", "license_key"),
            )
        except Failure as error:
            target.unlink(missing_ok=True)
            print(f"::warning::{name} download failed ({error})")


if __name__ == "__main__":
    try:
        fetch_vendor(Path(sys.argv[1]))
    except Failure as error:
        sys.exit(str(error))
    except Exception:  # noqa: BLE001 - A network error can contain a signed URL.
        sys.exit("MaxMind download failed.")

"""Validate City and ASN databases from provider archives."""

import hashlib
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import maxminddb

from .files import Failure, Record, digest, require


@dataclass(frozen=True)
class Database:
    """The expected MMDB metadata type and lookup fields for one edition."""

    database_type: str
    kind: Literal["city", "asn"]

    def inspect(self, path: Path, data: bytes, now: datetime) -> Record:
        """Check the build time and sample IPv4 and IPv6 lookups.

        The provider checks the archive at path and supplies the extracted MMDB bytes.
        Return the build time, archive size and both digests.
        """
        try:
            with maxminddb.open_database(io.BytesIO(data)) as reader:
                metadata = reader.metadata()
                require(metadata.database_type == self.database_type, "wrong database type")
                require(metadata.ip_version == 6, "expected IPv4 and IPv6")
                build = metadata.build_epoch
                require(type(build) is int and 0 < build <= now.timestamp(), "invalid build time")
                for address in ("8.8.8.8", "2001:4860:4860::8888"):
                    self._check_lookup(reader.get(address))
        except Failure:
            raise
        except Exception:  # noqa: BLE001 - Keep parser errors from vendor data out of job logs.
            raise Failure("unreadable MMDB") from None
        return Record(
            build_epoch=build,
            size=path.stat().st_size,
            archive_sha256=digest(path),
            mmdb_sha256=hashlib.sha256(data).hexdigest(),
        )

    def _check_lookup(self, record: object) -> None:
        """Reject missing records, invalid coordinates and out-of-range ASNs."""
        if not isinstance(record, dict):
            raise Failure("lookup failed")
        if self.kind == "city":
            location = record.get("location", {})
            if not isinstance(location, dict):
                raise Failure("missing coordinates")
            for field, limit in (("latitude", 90), ("longitude", 180)):
                value = location.get(field)
                require(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and -limit <= value <= limit,
                    f"invalid {field}",
                )
        elif self.kind == "asn":
            asn = record.get("autonomous_system_number")
            require(type(asn) is int and 0 < asn < 2**32, "invalid ASN")
        else:
            raise Failure("unsupported database kind")

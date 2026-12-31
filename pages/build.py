"""Build the public GeoIP directory from a snapshot of the feeds branch."""

import shutil
import sys
from datetime import UTC, datetime, timedelta
from html import escape
from importlib import import_module
from pathlib import Path
from string import Template
from tempfile import TemporaryDirectory

from publisher import github
from publisher.files import MANIFEST, MANIFEST_LIMIT, Failure, Record, require
from publisher.release import Publisher

ROOT = Path(__file__).parent
RELEASES = f"https://github.com/{github.REPO}/releases"
PROVIDERS = {"ip2location": "IP2Location LITE"}
if (ROOT.parent / "maxmind" / "publish.py").is_file():
    PROVIDERS["maxmind"] = "MaxMind GeoLite2"
EDITIONS = {"city": "City", "asn": "ASN"}


def render(template: str, **values: str) -> str:
    """Fill a local HTML template with escaped text or rendered fragments."""
    return Template((ROOT / template).read_text(encoding="utf-8")).substitute(values)


def deadlines(publisher: Publisher, key: str, epoch: int) -> tuple[datetime, datetime]:
    """Find when this build stops being current and when the publisher would flag a delay.

    Provider cutoffs change on whole UTC hours, including US daylight saving transitions.
    """
    hour = datetime.fromtimestamp(epoch, UTC).replace(minute=0, second=0, microsecond=0)
    due = None
    for _ in range(32 * 24):
        if due is None and publisher.cutoff(key, hour) > epoch:
            due = hour
        if due and publisher.alert_cutoff(key, hour) > epoch:
            return due, hour
        hour += timedelta(hours=1)
    raise Failure("no update window found for this edition")


def edition(publisher: Publisher, tag: str, key: str, record: Record) -> str:
    """Render a download from the immutable tag with its own build date and update window."""
    due, late = deadlines(publisher, key, record.build_epoch)
    built = datetime.fromtimestamp(record.build_epoch, UTC)
    name = publisher.filenames[key]
    return render(
        "edition.html",
        key=key,
        label=EDITIONS[key],
        built=built.isoformat(),
        date=built.strftime("%d %b %Y"),
        time=built.strftime("%H:%M UTC"),
        due=due.isoformat(),
        late=late.isoformat(),
        expected=due.strftime("%d %b %Y"),
        size=f"{record.size / 1_000_000:.2f} MB",
        filename=escape(name),
        download=escape(github.asset_url(tag, name)),
    )


def build(source: Path, output: Path) -> None:
    """Match feeds to immutable releases before copying their exact bytes to the site."""
    sections: list[str] = []
    shutil.copytree(ROOT / "static", output)
    for provider, title in PROVIDERS.items():
        path = source / provider / MANIFEST
        require(not path.parent.is_symlink() and not path.is_symlink(), "unexpected feed link")
        if not path.parent.exists():
            continue
        require(path.is_file(), "invalid feed file")
        require(path.stat().st_size <= MANIFEST_LIMIT, "manifest exceeds size limit")
        raw = path.read_bytes()
        publisher: Publisher = import_module(f"{provider}.publish").publisher
        manifest = publisher.parse_manifest(raw)
        tag = manifest.tag
        release = github.release_by_tag(tag)
        with TemporaryDirectory() as directory:
            published = publisher.public_manifest(release, Path(directory))
        require(published == raw, "feed differs from the published manifest")
        rows = []
        checksums = []
        for key, label in EDITIONS.items():
            record = manifest.records[key]
            rows.append(edition(publisher, tag, key, record))
            for kind, digest in (("archive", record.archive_sha256), ("MMDB", record.mmdb_sha256)):
                checksums.append(render("checksum.html", title=title, label=f"{label} {kind}", digest=digest))
        notice = (ROOT.parent / provider / "notice.html").read_text(encoding="utf-8")
        notice = f'<div class="notice">{notice}</div>'
        sections.append(
            render(
                "provider.html",
                title=title,
                provider=provider,
                tag=tag,
                release=f"{RELEASES}/tag/{tag}",
                manifest=f"{provider}/{MANIFEST}",
                rows="".join(rows),
                checksums="".join(checksums),
                before_downloads=notice if provider == "maxmind" else "",
                after_downloads=notice if provider != "maxmind" else "",
            )
        )
        (output / provider).mkdir()
        (output / provider / MANIFEST).write_bytes(raw)
    require(sections, "no published feeds found")
    (output / "index.html").write_text(render("index.html", feeds="".join(sections)), encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]))

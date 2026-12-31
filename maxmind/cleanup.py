"""Preview or remove MaxMind releases with expired databases."""

import os
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from publisher import github
from publisher.files import MANIFEST, Failure, require

from .archive import inspect_tar
from .publish import expired, publisher

# Verify expired files with the same archive checks, without the publication age limit.
verifier = replace(publisher, inspect=inspect_tar)


def cleanup_inventory(errors: list[str]) -> dict[str, github.Release]:
    """Report tags without releases. Only publication must stop until someone repairs them."""
    provider = publisher.provider
    releases = {
        release["tag_name"]: release
        for release in cast(list[github.Release], github.api("releases?per_page=100", paginate=True))
        if not release["draft"] and release["tag_name"].rpartition("-")[0] == provider
    }
    refs = cast(list[dict[str, str]], github.api(f"git/matching-refs/tags/{provider}-"))
    for ref in refs:
        tag = ref["ref"].removeprefix("refs/tags/")
        if tag in releases or tag.rpartition("-")[0] != provider:
            continue
        try:
            publisher.tag_order(tag)
        except Failure as error:
            errors.append(str(error))
            continue
        errors.append(f"Tag {tag} has no published release. Check it before publishing.")
    return releases


def delete_release(release: github.Release, feed: bytes | None) -> None:
    """Recheck the release and feed before deleting the release, then its exact tag."""
    tag = release["tag_name"]
    publisher.tag_order(tag)
    release_id = release["id"]
    require(type(release_id) is int and release_id > 0, "invalid release ID")
    current = github.release_by_tag(tag)
    require(
        current["id"] == release_id and current.get("immutable") is True and not current["draft"],
        "release changed during cleanup",
    )
    require(github.read_feed(publisher.provider)[0] == feed, "feed changed during cleanup")
    require(feed is None or publisher.parse_manifest(feed).tag != tag, "cannot remove the current release")
    try:
        github.api(f"releases/{release_id}", "DELETE")
    except Failure:
        raise Failure(f"Deletion unconfirmed. Check release and tag {tag} before publishing.") from None
    # GitHub can remove the tag even if the client misses the response.
    for _ in range(2):
        try:
            github.api(f"git/refs/tags/{tag}", "DELETE")
            return
        except Failure:
            pass
        try:
            refs = cast(list[dict[str, str]], github.api(f"git/matching-refs/tags/{tag}"))
        except Failure:
            continue
        if not any(ref["ref"] == f"refs/tags/{tag}" for ref in refs):
            return
    raise Failure(f"Check the remaining tag for deleted release {tag} before publishing.")


def cleanup(now: datetime, *, apply: bool = False) -> list[str]:
    """Keep the active feed online. Report expired builds even when no deletion is safe."""
    feed, _ = github.read_feed(publisher.provider)
    active = publisher.parse_manifest(feed) if feed is not None else None
    errors: list[str] = []
    if active:
        for key, record in active.records.items():
            if expired(record, now):
                errors.append(
                    f"URGENT: {active.tag} still serves expired {key} data. Publish a fresh pair now."
                )

    with TemporaryDirectory() as temporary:
        directory = Path(temporary)
        try:
            releases = cleanup_inventory(errors)
            if active:
                require(active.tag in releases, "feed points to a missing release")
                raw = publisher.public_manifest(releases[active.tag], directory)
                require(raw == feed, "feed differs from the published manifest")
        except Failure as error:
            return [*errors, str(error)]

        for tag, release in releases.items():
            if active and tag == active.tag:
                continue
            try:
                publisher.tag_order(tag)
            except Failure as error:
                errors.append(str(error))
                continue
            try:
                raw = publisher.public_manifest(release, directory)
                manifest = publisher.parse_manifest(raw, tag)
                if not any(expired(record, now) for record in manifest.records.values()):
                    continue
                paths = [
                    verifier.verified_archive(directory, manifest, key, now) for key in publisher.filenames
                ]
                github.check_assets(release, [directory / MANIFEST, *paths])
                if apply:
                    delete_release(release, feed)
                    print("Deleted", tag)
                else:
                    print("Would delete", tag)
            except Failure as error:
                errors.append(f"Cleanup failed for {tag} ({error})")
    return errors


def main() -> None:
    """Default to a preview. Only scheduled runs on the repository's main branch may delete."""
    try:
        apply = sys.argv[1:] == ["--apply"]
        require(apply or not sys.argv[1:], "Use no arguments for a preview or --apply for cleanup.")
        if apply:
            require(
                os.environ.get("GITHUB_REPOSITORY") == github.REPO
                and os.environ.get("GITHUB_REF") == "refs/heads/main"
                and os.environ.get("GITHUB_EVENT_NAME") == "schedule",
                "Only scheduled MaxMind cleanup on main can remove releases.",
            )
        errors = cleanup(datetime.now(UTC), apply=apply)
    except Failure as error:
        errors = [str(error)]
    except Exception:  # noqa: BLE001 - GitHub errors can include signed URLs.
        errors = ["MaxMind cleanup failed."]
    for message in errors:
        print(f"::error::{message}")
    sys.exit(bool(errors))


if __name__ == "__main__":
    main()

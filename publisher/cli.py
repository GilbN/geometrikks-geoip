"""Run a provider check or publish a release at the workflow commit."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from .files import Failure, require
from .release import Publisher


def main(publisher: Publisher) -> Never:
    """Run the requested mode and report only safe errors to GitHub Actions."""
    try:
        require(
            len(sys.argv) == 3 and sys.argv[2] in ("check", "publish"),
            "Specify a directory and check or publish.",
        )
        target = None
        if sys.argv[2] == "publish":
            target = os.environ.get("GITHUB_SHA")
            require(target, "Set GITHUB_SHA to the release commit.")
        with TemporaryDirectory() as temporary:
            errors = publisher.run(Path(sys.argv[1]), Path(temporary), datetime.now(UTC), target=target)
    except Failure as error:
        errors = [str(error)]
    except Exception as error:  # noqa: BLE001 - Log the category without URLs or response bodies.
        errors = [f"unexpected {type(error).__name__} during publication"]
    for message in errors:
        print(f"::error::{message}")
    sys.exit(bool(errors))

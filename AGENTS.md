# GeoMetrikks GeoIP agent guide

This repository publishes City and ASN databases from IP2Location LITE and MaxMind GeoLite2 for GeoMetrikks.
Keep application code in the GeoMetrikks repository. Keep database files and archives out of Git.

## Development

Use Python 3.13 and `uv`. Keep dependencies in [pyproject.toml](pyproject.toml).
Use `uv` to update [uv.lock](uv.lock) and commit it with dependency changes.

- Annotate function parameters and return types, including test helpers.
- Give each module, class, function and method a docstring. Explain failure conditions and side effects where they matter.
- Run the [local checks](README.md#check-the-publisher-locally) before pushing. Ruff checks annotations and docstrings. Treat `ty` warnings as errors.
- Use the synthetic MMDBs, HTTP responses and in-memory GitHub repository in [tests/fixtures.py](tests/fixtures.py).
  The tests need no credentials. A manual run on `main` downloads real vendor files even with **Publish** clear.
- Test shared behavior in [tests/test_publisher.py](tests/test_publisher.py).
  Give each provider its own `test_*.py` file in [tests/](tests/). Local checks and CI use the same directory.
  Use `check_cli_modes` to test each provider's command-line entry point.

## Where changes belong

- Keep vendor downloads, archive checks, edition schedules and attribution in [ip2location/](ip2location/) or [maxmind/](maxmind/).
- [publisher/cli.py](publisher/cli.py) handles `check` and `publish`. Pass the provider's configured `Publisher` to `main`.
- [publisher/files.py](publisher/files.py) checks redirects and download sizes. Send authorization headers only on the initial request.
  Follow redirects with fresh requests to allowed HTTPS hosts. Reject redirects that contain vendor credentials.
  The workflow logs messages from `Failure` and `require` verbatim. Use fixed text and validated identifiers.
  Keep raw exceptions and command output out of these messages.
- [publisher/mmdb.py](publisher/mmdb.py) checks database metadata and sample IPv4 and IPv6 lookups.
- [publisher/release.py](publisher/release.py) applies each edition's cutoffs, validates manifests and recovers pending releases.
- [publisher/github.py](publisher/github.py) reads and writes releases and feeds. It downloads public assets without credentials.
- [pages/build.py](pages/build.py) checks each feed against its immutable release and builds the public site.
  Keep each provider's HTML attribution beside its release notice. Follow the [provider setup steps](README.md#add-a-provider).
- Set schedules and permissions separately in the [IP2Location](.github/workflows/ip2location.yml) and [MaxMind](.github/workflows/maxmind.yml) workflows.
  The IP2Location workflow runs offline tests for both providers on pushes and pull requests.
  Pin actions to full commit SHAs. Set `persist-credentials: false` on checkout.
  Pass vendor credentials only to the download step. Pass the GitHub write token only to the release script.
  Use a concurrency group per provider with `cancel-in-progress: false` so a new run cannot interrupt publication.

For [another provider](README.md#add-a-provider), reuse the shared publisher.
Keep credentials, notices, tags and feed paths separate. Check redistribution and retention rights before enabling publication.

## MaxMind

- Leave [MaxMind setup and first publication](README.md#maxmind) to the maintainer.
  Scheduled runs need a verified MaxMind feed to publish updates. An IP2Location feed alone does not qualify.
- Send HTTP Basic credentials only to `download.maxmind.com`. Follow the signed storage redirect without those credentials.
- Check the dated directory, MMDB and notices in memory. Preserve the original `.tar.gz` archives.
- Test City and ASN deadlines separately in [tests/test_maxmind.py](tests/test_maxmind.py).
  Cover Eastern midnight in both standard and daylight time.
- When one edition changes, check both `download_url` values against the new release tag.
  A reused archive keeps its original build time, size and hashes.
- Apply the [MaxMind retention limit](README.md#maxmind-retention) to each original MMDB build, including reused and pending files.
  Run cleanup under the publisher's concurrency group. Keep the active release online and alert if it expires.

## Release rules

1. Preserve the original archives and their license files. Never log credentials or signed download URLs.
2. To create or recover a provider's first feed, require a manual run on `main` with **Publish** selected.
   Both City and ASN must be current. Scheduled runs can publish updates only after that provider has a verified feed.
   Follow the [late file and recovery rules](README.md#late-files-and-failed-runs).
3. Use the provider's [manifest](README.md#find-a-release) to identify a release.
   All providers use `archive_sha256` for the original archive and `mmdb_sha256` for the extracted database.
   Set `make_latest` to `"false"` when publishing. GitHub's Latest label spans all providers.
4. Verify the immutable release and download its assets anonymously before updating `feeds`.
   Write the exact public manifest bytes. Stop if another writer changed that provider's feed to a different manifest.
5. Keep published tags intact except when [MaxMind cleanup](maxmind/cleanup.py) removes an expired release.
   A failed feed update can leave a valid release waiting for verification.
   Check for a pending release before creating another one.
6. Keep the current feed and its release readable. If you change manifest fields, editions, asset names or archive checks,
   test against the previous format. Provide a migration for incompatible changes.

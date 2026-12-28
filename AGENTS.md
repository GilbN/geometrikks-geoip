# GeoMetrikks GeoIP agent guide

This repository publishes IP2Location LITE City and ASN databases for GeoMetrikks.
Keep application code in the GeoMetrikks repository. Keep database files and archives out of Git.

## Development

Use Python 3.13 and `uv`. Keep dependencies in [pyproject.toml](pyproject.toml).
Use `uv` to update [uv.lock](uv.lock) and commit it with dependency changes.

- Annotate function parameters and return types, including test helpers.
- Give each module, class, function and method a docstring. Explain failure conditions and side effects where they matter.
- Run the [local checks](README.md#check-the-publisher-locally) before pushing. Ruff checks annotations and docstrings. Treat `ty` warnings as errors.
- Use synthetic MMDBs and the in-memory GitHub repository in [the tests](ip2location/test_publish.py).
  The tests need no credentials. A manual run on `main` downloads real vendor files even with **Publish** clear.
- Local checks and CI discover tests only under `ip2location/`. If you add tests elsewhere,
  include them in the workflow and the README's local commands.

## Where changes belong

- [ip2location/](ip2location/) owns vendor downloads, archive validation, build dates and attribution.
- [publisher/files.py](publisher/files.py) checks redirects and download sizes.
  The workflow logs messages from `Failure` and `require` verbatim. Use fixed text and validated identifiers.
  Keep raw exceptions and command output out of these messages.
- [publisher/release.py](publisher/release.py) selects editions, validates manifests and recovers pending releases.
- [publisher/github.py](publisher/github.py) reads and writes releases and feeds. It downloads public assets without credentials.
- [The workflow](.github/workflows/ip2location.yml) controls scheduling and permissions.
  Pin actions to full commit SHAs. Set `persist-credentials: false` on checkout.
  Pass the vendor token only to the download step. Pass the GitHub write token only to the release script.
  Use a concurrency group per provider with `cancel-in-progress: false` so a new run cannot interrupt publication.

For [another provider](README.md#add-a-provider), reuse the shared publisher.
Keep credentials, notices, tags and feed paths separate. Check redistribution and retention rights before enabling publication.

## Release rules

1. Preserve the original archives and their license files. Never log tokens or signed download URLs.
2. Require current City and ASN files for the first feed. For later releases, follow the [late file and recovery rules](README.md#late-files-and-failed-runs).
3. Use the provider's [manifest](README.md#find-a-release) to identify a release.
   Set `make_latest` to `"false"` when publishing. GitHub's Latest label spans all providers.
4. Verify the immutable release and download its assets anonymously before updating `feeds`.
   Write the exact public manifest bytes. Stop if another writer changed that provider's feed to a different manifest.
5. Keep published tags intact. A failed feed update can leave a valid release waiting for verification.
   Check for a pending release before creating another one.
6. Keep the current feed and its release readable. If you change manifest fields, editions, asset names or archive checks,
   test against the previous format. Provide a migration for incompatible changes.

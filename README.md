# geometrikks-geoip

Download original [IP2Location](https://www.ip2location.com) LITE and [MaxMind GeoLite2](https://www.maxmind.com)
archives from [GeoIP feeds](https://geoip.geometrikks.dev/).
This independent [GeoMetrikks](https://github.com/GilbN/geometrikks) mirror requires no account or token.

By downloading or using the MaxMind databases, you agree to the [GeoLite End User License Agreement][eula].

## Find a release

Select **Download** beside City or ASN.
Open **SHA-256 checksums** to [verify the files](#verify-the-files).

For automatic updates, read the provider's manifest once per update.
If Pages is stale or unavailable, use `feeds`. If the manifest is missing, check the workflow.

| Provider | Pages | Branch | Workflow | Tag |
| --- | --- | --- | --- | --- |
| `ip2location` | [Manifest][manifest] | [Feed][feeds] | [IP2Location][runs] | `ip2location-YYYY.MM.DD.N` |
| `maxmind` | [Manifest][mm-manifest] | [Feed][mm-feeds] | [MaxMind][mm-runs] | `maxmind-YYYY.MM.DD.N` |

### Download from the manifest

Check that `schema` is `1`. Compare the provider and tag with the table.
The tag shows the UTC publication date. Revision `N` starts at 1 daily for each provider.

Download from the manifest's HTTPS URLs. Both must point to the same immutable release.
GitHub redirect URLs expire.
If a [MaxMind release expires](#maxmind-retention), read the current manifest again.

| Database | Manifest field | Archive | MMDB path |
| --- | --- | --- | --- |
| [DB11 City](https://lite.ip2location.com/database/db11-ip-country-region-city-latitude-longitude-zipcode-timezone) | `city.download_url` | `IP2LOCATION-LITE-DB11.MMDB.ZIP` | `IP2LOCATION-LITE-DB11.MMDB` |
| [IP2Location ASN](https://lite.ip2location.com/database-asn) | `asn.download_url` | `IP2LOCATION-LITE-ASN.MMDB.ZIP` | `IP2LOCATION-LITE-ASN.MMDB` |
| GeoLite2 City | `city.download_url` | `GeoLite2-City.tar.gz` | `GeoLite2-City_YYYYMMDD/GeoLite2-City.mmdb` |
| GeoLite2 ASN | `asn.download_url` | `GeoLite2-ASN.tar.gz` | `GeoLite2-ASN_YYYYMMDD/GeoLite2-ASN.mmdb` |

If both URLs are absent in v1, find the [release][releases] by tag. Download by filename.
If only one is missing, reject the manifest.

### Verify the files

Use the manifest's `city` or `asn` record. The site rounds file sizes.
The `build_epoch` field gives the MMDB build time in Unix seconds.

1. Before extraction, compare the archive's byte count and SHA-256 with `size` and `archive_sha256`.
2. Before use, compare the extracted database's SHA-256 with `mmdb_sha256`.

Discard mismatched files. Checksums detect corruption. You still trust GitHub and the maintainers.

## Database license

GeoMetrikks GeoIP uses the IP2Location LITE database for [IP geolocation](https://www.ip2location.com).
GeoMetrikks GeoIP uses the IP2Location LITE ASN database for [autonomous system lookup](https://www.ip2location.com).

Copyright © Hexasoft Development Sdn. Bhd. The [IP2Location terms](https://www.ip2location.com/lite-terms)
cover both databases under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

This product includes GeoLite data from [MaxMind](https://www.maxmind.com).
The [GeoLite agreement][eula] covers these databases separately from the publisher code.
Use updates promptly and delete old copies within 30 days of each MaxMind update.

When redistributing files, keep the copyright, license and attribution notices for
[IP2Location](ip2location/NOTICE.md) or [MaxMind](maxmind/NOTICE.md).

## Set up the publisher

Publish each provider's first feed manually. Until then, scheduled runs only check downloads.
Later runs publish updates automatically. Pushes and pull requests cannot publish databases.

### Prepare the repository

1. Enable [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
   in [repository settings](https://github.com/GilbN/geometrikks-geoip/settings).
2. Check that the [IP2Location](.github/workflows/ip2location.yml) and [MaxMind](.github/workflows/maxmind.yml) workflows are on `main`.
3. Allow each workflow to update its own manifest on `feeds`.

Only the download step receives vendor credentials.

### IP2Location

Save an [IP2Location download token](https://lite.ip2location.com/faq?lang=en_US) as the
[repository secret][secrets] `IP2LOCATION_TOKEN`.

### MaxMind

Set both [repository secrets][secrets] before scheduled checks start on `main`.
Downloads fail without `MAXMIND_ACCOUNT_ID` or `MAXMINDDB_LICENSE_KEY`.

Before publication, review [Section 6 of the GeoLite agreement][eula].
The download page and release notes link to the agreement.
If you redistribute the databases, you must pass the required terms on to recipients.

The downloader sends HTTP Basic credentials only to `download.maxmind.com`.
It follows the [signed redirect](https://dev.maxmind.com/geoip/updating-databases/) without credentials.
The publisher checks the MMDB, `COPYRIGHT.txt` and `LICENSE.txt` inside each archive.

### Check the files before publication

Manual runs download both archives even with **Publish** clear. [Local checks](#check-the-publisher-locally) run offline.

1. In [IP2Location][runs] or [MaxMind][mm-runs], select **Run workflow** on `main`.
2. Start the run with **Publish a verified release and update the feed** clear.
3. Compare both build dates in the log with the [schedule](#check-the-schedule).
   If the log says `Waiting for all databases to be current`, wait for the missing update.

### Publish the first feed

Both databases must be current. GitHub locks the tag and files at publication.
The publisher verifies all public assets without credentials before updating `feeds`.

1. Start a new run on `main` with **Publish** selected.
2. Open the [release][releases] with the tag after `Updated feed to` in the log.
3. Check that `manifest-v1.json` matches the feed byte for byte.
   If the feed is missing, [recover the release](#late-files-and-failed-runs).

## Late files and failed runs

**A failed run can update the feed.** If one download fails, the publisher can reuse that edition's verified archive and original build time.
If neither build changes, the publisher skips publication.

### Check the schedule

| Provider | Updates | Workflow checks in UTC |
| --- | --- | --- |
| IP2Location | Both editions on the 1st and 15th | 06:00 on days 1 to 3, 15 to 17 and Sundays |
| [MaxMind](https://support.maxmind.com/knowledge-base/articles/download-and-update-maxmind-databases) | City on Tuesdays and Fridays, ASN every weekday | 01:17 and 06:17 Tuesday through Saturday |

IP2Location accepts builds from 00:00 UTC the day before each update. Alerts start at 00:00 UTC the day after.

For MaxMind, use each edition's latest scheduled date in US Eastern time.
Builds from 00:00 UTC that day qualify. Alerts start at the next Eastern midnight.

### Recover a release

Before retrying, check the failed step. Compare the feed tag with [published releases][releases].
Keep published tags intact. If verification or a feed update fails, the publisher retries the pending release first.

| Problem | Action |
| --- | --- |
| Download or validation failed | Check the affected edition's `build_epoch` in the feed. |
| Upload failed | Check for an incomplete draft. |
| First release exists but the feed is missing | Repeat [first publication](#publish-the-first-feed) with both builds current. |
| Feed points to an earlier release | Wait for the next run or publish manually on `main`. |
| Conflicting checksums, concurrent feed change or multiple pending releases | Stop. Compare the feed with the release manifests. |

### MaxMind retention

Each build expires **25 days after its MMDB build time**. Reuse never resets this limit.
For publication or recovery, both builds must stay valid through the next UTC midnight and the full 20-minute job.
If a pending release is too old, wait for cleanup before retrying.

[Cleanup](maxmind/cleanup.py) runs daily at 09:37 UTC, independently of downloads.
It skips drafts and IP2Location releases.

| MaxMind release | When either build expires |
| --- | --- |
| Current | The feed stays online. Cleanup fails daily with `URGENT`. Restore both downloads. Publish a fresh pair immediately. |
| Earlier or pending | Cleanup verifies both archives, then deletes the release and tag. |

The [30-day deletion deadline](#database-license) still applies.
For a read-only preview, sign in to GitHub CLI. Run `uv run --no-sync python -m maxmind.cleanup`.

If deletion fails, check the release and tag in the log. A leftover tag blocks publication.
Cleanup continues for other releases. Remove the tag only after the release is gone and the feed points elsewhere.
Never reuse that tag.

### Maintain the workflow

Enable GitHub Actions failure notifications. Check release dates monthly.
After [60 days of inactivity](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows), GitHub can disable scheduled runs.
If disabled, enable the workflow in Actions. Publish missed updates manually on `main`.

To rotate credentials, replace `IP2LOCATION_TOKEN` or `MAXMINDDB_LICENSE_KEY` in [repository secrets][secrets].
Verify both downloads before revoking the old credential.

## GeoIP feeds on GitHub Pages

The [Pages workflow](.github/workflows/pages.yml) rebuilds after scheduled and manual runs, including failures.
Changes to the site, publisher, providers or Pages workflow also trigger builds.
Only `main` deploys. If a release is unavailable or its manifest differs from `feeds`, the current site stays online.

To retry, run **GeoIP Pages** on `main`. This uses no vendor downloads and creates no releases.
Compare each [Pages manifest](#find-a-release) with its copy on `feeds`.

### Build the site locally

Install the [publisher dependencies](#check-the-publisher-locally). Sign in to GitHub CLI.
From the repository root, build the site with public manifests. No vendor credentials are necessary.

```sh
git fetch origin feeds
work=$(mktemp -d)
git archive origin/feeds | tar -x -C "$work"
uv run --no-sync python -m pages.build "$work" "$work/site"
```

Open `$work/site/index.html` to check downloads and checksums.

## Check the publisher locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Run the offline checks from the repository root.

```sh
uv sync --locked --python 3.13
uv run --no-sync ruff check
uv run --no-sync ty check --error-on-warning
uv run --no-sync python -m unittest discover -s tests -v
```

Expect no Ruff or ty errors or warnings. The tests simulate releases without credentials and must end with `OK`.

## Add a provider

Check that the provider permits redistribution, retention and immutable releases.

### Configure the publisher

1. Use [IP2Location](ip2location/publish.py) as a template for `publish.py`.
2. Give the [shared publisher](publisher/release.py) a unique name for the [tag prefix and feed directory](#find-a-release).
3. Set `cutoff` and `alert_cutoff` per edition. Both take the edition key and current UTC time.
   Each returns the earliest acceptable build time in Unix seconds.
   Every edition must meet `cutoff` for the first feed. Builds older than `alert_cutoff` fail checks.
4. Pass the publisher to [main](publisher/cli.py) for `check` and `publish`.

### Download and check the archives

1. Give the provider its own [workflow](.github/workflows/ip2location.yml), schedule and credentials.
   Pass credentials only to the download step.
2. Keep package codes in the provider directory.
   IP2Location uses [MMDB codes](https://blog.ip2location.com/knowledge-base/using-ip2location-mmdb-with-tshark-for-ip-geolocation/) `DB11LITEMMDB` and `DBASNLITEMMDB`.
3. For authorization headers, pass a `Request` to [download](publisher/files.py).
   List sensitive query parameters in `credential_fields`. Only the first request carries credentials.
   Redirects cannot repeat protected parameter names, values, tokens, authorization values or Basic passwords.
   The Basic username cannot match a full path segment, query name or query value.
4. Create a [Database](publisher/mmdb.py) with the expected MMDB type and lookup kind, `city` or `asn`.
5. Check the archive contents and license notices.
6. Pass the archive path, MMDB bytes and current UTC time to `Database.inspect`.
7. Test offline with the [shared fixtures](tests/fixtures.py) and [example provider](tests/test_publisher.py).

### Include the provider on GitHub Pages

1. Add the provider name and display title to `PROVIDERS` in [pages/build.py](pages/build.py).
2. Put [notice.html](ip2location/notice.html) beside `NOTICE.md`. Keep both attributions in sync.
3. In the [Pages workflow](.github/workflows/pages.yml), add the provider directory to `push.paths`.
4. Add the workflow name to `workflow_run.workflows`.

[secrets]: https://github.com/GilbN/geometrikks-geoip/settings/secrets/actions
[manifest]: https://geoip.geometrikks.dev/ip2location/manifest-v1.json
[feeds]: https://raw.githubusercontent.com/GilbN/geometrikks-geoip/refs/heads/feeds/ip2location/manifest-v1.json
[releases]: https://github.com/GilbN/geometrikks-geoip/releases
[runs]: https://github.com/GilbN/geometrikks-geoip/actions/workflows/ip2location.yml
[mm-manifest]: https://geoip.geometrikks.dev/maxmind/manifest-v1.json
[mm-feeds]: https://raw.githubusercontent.com/GilbN/geometrikks-geoip/refs/heads/feeds/maxmind/manifest-v1.json
[mm-runs]: https://github.com/GilbN/geometrikks-geoip/actions/workflows/maxmind.yml
[eula]: https://www.maxmind.com/en/geolite/eula

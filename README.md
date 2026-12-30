# geometrikks-geoip

Download the original [IP2Location](https://www.ip2location.com) LITE archives from
[GeoIP feeds](https://geoip.geometrikks.dev/). You do not need an account or token.

This independent mirror provides two databases for [GeoMetrikks](https://github.com/GilbN/geometrikks).
[DB11 City](https://lite.ip2location.com/database/db11-ip-country-region-city-latitude-longitude-zipcode-timezone)
maps an IP address to a location. [ASN](https://lite.ip2location.com/database-asn) gives its autonomous system number.

## Find a release

For a manual download, select **Download** next to City or ASN.
Open **SHA-256 checksums** to [verify the files](#verify-the-files).

For automatic updates, read the [IP2Location manifest][manifest] once per update.
If GitHub Pages is unavailable or out of date, read the [manifest on the `feeds` branch][feeds].
If that file is missing, check the [IP2Location workflow runs][runs].

### Download from the manifest

Check that `schema` is `1` and `provider` is `ip2location`.
Check that `tag` has the form `ip2location-YYYY.MM.DD.N`.
The date is the UTC publication date. The revision `N` starts at 1 each day.

Download each ZIP from its HTTPS URL in the manifest. GitHub's redirect URLs expire.

| Manifest field | Original ZIP | Database inside the ZIP |
| --- | --- | --- |
| `city.download_url` | `IP2LOCATION-LITE-DB11.MMDB.ZIP` | `IP2LOCATION-LITE-DB11.MMDB` |
| `asn.download_url` | `IP2LOCATION-LITE-ASN.MMDB.ZIP` | `IP2LOCATION-LITE-ASN.MMDB` |

Both URLs point to the same immutable release, even when only one database changes.
Each record gives the MMDB build time in Unix seconds as `build_epoch`.

Earlier v1 manifests omit both URLs. In that case, find the [release][releases] by tag.
Download the ZIP by filename. If only one URL is missing, reject the manifest.

### Verify the files

Use the matching record in the [manifest][manifest], `city` or `asn`.
The site shows both checksums but rounds the ZIP size.
If any value differs, discard the download.

| When | What to check | Manifest field |
| --- | --- | --- |
| Before extraction | Exact ZIP size in bytes | `size` |
| Before extraction | SHA-256 checksum of the ZIP | `archive_sha256` |
| Before use | SHA-256 checksum of the extracted MMDB | `mmdb_sha256` |

Checksums detect corruption. You trust GitHub and the maintainers for the files and manifest.

## Database license

GeoMetrikks GeoIP uses the IP2Location LITE database for [IP geolocation](https://www.ip2location.com).
GeoMetrikks GeoIP uses the IP2Location LITE ASN database for [autonomous system lookup](https://www.ip2location.com).

Copyright © Hexasoft Development Sdn. Bhd.
The [IP2Location terms](https://www.ip2location.com/lite-terms) list both databases under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
If you redistribute the files, keep the [attribution](ip2location/NOTICE.md), copyright and license notices.

## Set up the publisher

Until a maintainer publishes the first feed, scheduled runs only check the files.
After that, scheduled runs publish updates automatically.
Pushes and pull requests run offline checks and cannot publish through this workflow.

### Prepare the repository

1. In [repository settings](https://github.com/GilbN/geometrikks-geoip/settings), enable
   [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases).
   The publisher rejects mutable releases.
2. Check that the [IP2Location workflow](.github/workflows/ip2location.yml) is on `main`.
3. Check that the `feeds` branch exists and allows the publishing job to update `ip2location/manifest-v1.json`.
4. Create an [IP2Location download token](https://lite.ip2location.com/faq?lang=en_US).
5. Save it as a [repository secret](https://github.com/GilbN/geometrikks-geoip/settings/secrets/actions) named `IP2LOCATION_TOKEN`.
   Only the download step receives the token.

### Check the files before publication

A manual run on `main` downloads both ZIPs even with **Publish** clear.
For tests without vendor downloads, [check the publisher locally](#check-the-publisher-locally).

1. In [IP2Location][runs], select **Run workflow** on `main`.
2. Leave **Publish a verified release and update the feed** clear.
3. Start the run.
4. Compare both build dates in the log with the [update schedule](#check-the-schedule).
   If the log says `Waiting for all databases to be current`, wait for the missing update.

### Publish the first feed

Both databases must be current. When you publish, GitHub locks the release tag and its files.

1. Start a new [IP2Location run][runs] on `main` with **Publish** selected.
2. Find the tag after `Updated feed to` in the run log.
3. Open the [release][releases] with that tag.
4. Check that the [feed manifest][feeds] matches the release's `manifest-v1.json` byte for byte.

The publisher verifies the public manifest and both ZIPs without credentials before it updates `feeds`.
If the feed is missing, follow the [recovery steps](#late-files-and-failed-runs).

## Late files and failed runs

A failed run can still update the feed. Before you retry, compare the [feed tag][feeds] with the [published releases][releases].

If one database has a new build, the publisher can reuse the other database's verified ZIP and original build time.
For example, if the ASN download fails, the publisher can still release a new City build.
The run reports a failure for any download or validation error.
If neither build changes, the publisher skips publication.

### Check the schedule

The workflow runs at 06:00 UTC on days 1 to 3, days 15 to 17 and every Sunday.
The publisher expects both updates at 00:00 UTC on the 1st and 15th of each month.
It accepts builds from the preceding 24 hours. The check fails if an update is 24 hours overdue.

For the update due on the 15th, the earliest acceptable build time is 00:00 UTC on the 14th.
The publisher starts reporting older builds as overdue at 00:00 UTC on the 16th.

### Recover a release

Check the [run log][runs] for the failed step. Keep all published tags intact.
If public verification or the feed update fails, the release remains pending.
The publisher checks that release before it creates another one.

| What you find | What to do |
| --- | --- |
| Checksums conflict, the feed changed during publication or several releases await verification | Stop. Compare the feed with the release manifests before you retry. |
| A download or validation failed | Check the build time of the affected database in the feed. |
| A draft upload failed | Check for an incomplete draft before you rerun the workflow. |
| GitHub published the first release, but the feed is missing | Run **IP2Location** on `main` with **Publish** selected. Recovery requires two current builds. |
| The feed still points to an earlier release | Let the next scheduled run retry. To retry sooner, run **IP2Location** on `main` with **Publish** selected. |

### Maintain the workflow

Enable GitHub Actions failure notifications. Check the workflow and release dates monthly.
GitHub can [disable scheduled runs after 60 days of inactivity](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows).
If GitHub disables the workflow, enable it again in [Actions][runs].
To publish missed updates, start a manual run on `main` with **Publish** selected.

To rotate the download token, replace `IP2LOCATION_TOKEN` first. Then revoke the old token.

## GeoIP feeds on GitHub Pages

The [Pages workflow](.github/workflows/pages.yml) compares each feed with the manifest from its immutable release.
If the bytes differ or the release is unavailable, the current site stays online.

Pages rebuilds after every scheduled or manual publisher run, including failed runs.
Changes to the site, publisher, provider files or Pages workflow also trigger a build.
Only `main` can deploy the site.

To retry a deployment, run **GeoIP Pages** on `main`.
This workflow does not download vendor files or create a release.
After deployment, compare the [Pages manifest][manifest] with the [manifest on `feeds`][feeds].

### Build the site locally

Install the [publisher dependencies](#check-the-publisher-locally).
Sign in to GitHub CLI. The build reads release metadata and downloads public manifests.
You do not need vendor credentials.

Run these commands from the repository root.

```sh
git fetch origin feeds
work=$(mktemp -d)
git archive origin/feeds | tar -x -C "$work"
uv run --no-sync python -m pages.build "$work" "$work/site"
```

Open `$work/site/index.html` to check the downloads and checksums.

## Check the publisher locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
Run these commands from the repository root.

```sh
uv sync --locked --python 3.13
uv run --no-sync ruff check
uv run --no-sync ty check --error-on-warning
uv run --no-sync python -m unittest discover -s tests -v
```

Ruff and ty must report no errors or warnings. The test run must end with `OK`.
The tests generate small MMDB files and simulate GitHub releases. They need no credentials.

## Add a provider

Before you enable publication, check the provider's redistribution and retention terms.
Confirm that the provider permits immutable releases.

### Configure the publisher

1. Use [IP2Location](ip2location/publish.py) as a template for the provider's `publish.py`.
2. Give the [shared publisher](publisher/release.py) a unique provider name.
   It uses this name for the tag prefix and feed directory. See [Find a release](#find-a-release) for the manifest format.
3. Set `cutoff` and `alert_cutoff` for each edition.
   Both functions take the edition key and the current UTC time.
   Each returns the earliest acceptable build time in Unix seconds.
   The first feed requires every edition to meet `cutoff`. A build older than `alert_cutoff` fails the check.
4. Pass the configured publisher to [main](publisher/cli.py) for the `check` and `publish` commands.

### Download and check the archives

Give the provider its own [workflow](.github/workflows/ip2location.yml), schedule and credentials.
Pass vendor credentials only to the download step.
Keep package codes in the provider directory. IP2Location uses the [MMDB package codes](https://blog.ip2location.com/knowledge-base/using-ip2location-mmdb-with-tshark-for-ip-geolocation/)
`DB11LITEMMDB` and `DBASNLITEMMDB`.

If the vendor requires an authorization header, pass a `Request` to [download](publisher/files.py).
The downloader sends the header only on the first request.
List query parameters that contain credentials in `credential_fields`.

The downloader rejects redirects that repeat those parameter names or their original values.
It also rejects redirects that contain the vendor token, authorization value or decoded Basic password.
For Basic authentication, it rejects the username as a complete path segment, query name or query value.

1. Create a [Database](publisher/mmdb.py) with the expected MMDB type and lookup kind, `city` or `asn`.
2. Check the archive contents and license notices.
3. Pass the archive path, MMDB bytes and current UTC time to `Database.inspect`.
4. Use the [shared fixtures](tests/fixtures.py) for offline tests.
   The [example provider](tests/test_publisher.py) uses separate schedules and compressed tar archives.

### Include the provider on GitHub Pages

1. Add the provider name and display title to `PROVIDERS` in [pages/build.py](pages/build.py).
2. Put the provider's HTML attribution in [notice.html](ip2location/notice.html) beside its `NOTICE.md`.
   If the attribution changes, update both files.
3. In the [Pages workflow](.github/workflows/pages.yml), add the provider directory to `push.paths`.
4. Add the provider's workflow name to `workflow_run.workflows`.

[manifest]: https://geoip.geometrikks.dev/ip2location/manifest-v1.json
[feeds]: https://raw.githubusercontent.com/GilbN/geometrikks-geoip/refs/heads/feeds/ip2location/manifest-v1.json
[releases]: https://github.com/GilbN/geometrikks-geoip/releases
[runs]: https://github.com/GilbN/geometrikks-geoip/actions/workflows/ip2location.yml

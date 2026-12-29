# geometrikks-geoip

An independent mirror of [IP2Location](https://www.ip2location.com) LITE
[DB11 City](https://lite.ip2location.com/database/db11-ip-country-region-city-latitude-longitude-zipcode-timezone)
and [ASN](https://lite.ip2location.com/database-asn) for [GeoMetrikks](https://github.com/GilbN/geometrikks).
Downloads from this mirror need no account or token.

## Find a release

After the first successful publication, read the
[IP2Location manifest](https://raw.githubusercontent.com/GilbN/geometrikks-geoip/refs/heads/feeds/ip2location/manifest-v1.json).
If the file is missing, check the [publisher runs](https://github.com/GilbN/geometrikks-geoip/actions/workflows/ip2location.yml).
Read one manifest per update. Use `city.download_url` and `asn.download_url` for the archives you need.
Both links point to the same immutable [release](https://github.com/GilbN/geometrikks-geoip/releases), even when only one database changed.
Use the HTTPS links as published. GitHub's redirect targets expire.

| Record | Original ZIP | MMDB file |
| --- | --- | --- |
| `city` | `IP2LOCATION-LITE-DB11.MMDB.ZIP` | `IP2LOCATION-LITE-DB11.MMDB` |
| `asn` | `IP2LOCATION-LITE-ASN.MMDB.ZIP` | `IP2LOCATION-LITE-ASN.MMDB` |

Check for schema `1`, provider `ip2location` and a tag of the form
`ip2location-YYYY.MM.DD.N`. The date is the UTC publication date. The revision starts at 1 each day.
Each record has its own MMDB build time in Unix seconds (`build_epoch`), ZIP size in bytes
(`size`) and SHA-256 digests for the archive (`archive_sha256`) and extracted database (`mmdb_sha256`).

Earlier v1 manifests have no download links. For those releases, use the tag and filenames above.
The next release of each provider adds both links. Existing releases stay unchanged.

Check the archive size and digest before extraction. Check the extracted MMDB digest before use.
The hashes detect corruption. You trust GitHub and the maintainers of this repository for the files and manifest.

## GeoIP feeds on GitHub Pages

[GeoIP feeds](https://geoip.geometrikks.dev/) lists builds, downloads and checksums.
Use the [IP2Location feed](https://geoip.geometrikks.dev/ip2location/manifest-v1.json) for updates.
If Pages is unavailable or behind, use the [manifest on `feeds`](#find-a-release).

The [Pages workflow](.github/workflows/pages.yml) compares each feed with the manifest from its immutable release.
If the bytes differ or the release is unavailable, the current site stays online.
Pages rebuilds after each scheduled or manual publisher run, even if one edition was late.
Changes to the site, publisher or provider files also trigger a build. Only `main` can deploy.
To retry a deployment, run **GeoIP Pages** on `main`. This does not download vendor files or create a release.

To build locally, install the [publisher dependencies](#check-the-publisher-locally) and sign in to GitHub CLI.
The build reads release metadata and downloads public manifests. It needs no vendor credentials.

```sh
git fetch origin feeds
work=$(mktemp -d)
git archive origin/feeds | tar -x -C "$work"
uv run --no-sync python -m pages.build "$work" "$work/site"
```

## Set up the publisher

Only maintainers need these steps. Scheduled runs check the files until you publish the first feed manually.
After that, scheduled runs publish updates automatically.

1. Enable [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
   in the [repository settings](https://github.com/GilbN/geometrikks-geoip/settings) before the first publication.
   GitHub locks the assets and tag at publication. The feed rejects mutable releases.
2. Keep the workflow on `main`. The `feeds` branch must exist and allow the publishing job
   to update `ip2location/manifest-v1.json`.
3. Create an [IP2Location download token](https://lite.ip2location.com/faq?lang=en_US).
   Save it as the [Actions secret](https://github.com/GilbN/geometrikks-geoip/settings/secrets/actions)
   `IP2LOCATION_TOKEN`. To rotate it, replace the secret and revoke the previous token.
4. Open [IP2Location](https://github.com/GilbN/geometrikks-geoip/actions/workflows/ip2location.yml).
   Select **Run workflow** on `main`. Leave **Publish** clear to validate the files without publishing.
5. Review the build dates. Select **Publish** on a new run to publish the first complete pair.
   Check that the public manifest matches the copy attached to the release.

The workflow checks at 06:00 UTC on days 1 to 3, days 15 to 17 and Sundays.
It uses the [MMDB package codes](https://blog.ip2location.com/knowledge-base/using-ip2location-mmdb-with-tshark-for-ip-geolocation/)
`DB11LITEMMDB` and `DBASNLITEMMDB`. Only the download step receives the vendor token.
Pushes and pull requests run offline tests. They cannot publish through this workflow.

## Late files and failed runs

IP2Location updates these databases on the 1st and 15th UTC. A build from the
preceding 24 hours also counts as current. The first release needs two current files.
An edition still behind 24 hours after the expected date causes a failed check.

When one database advances, the publisher can reuse the previous verified ZIP for the other.
It preserves that file's build time. A download or validation error still fails the run,
even when the other database ships. Unchanged builds produce no new release.

- Check failed runs in Actions. Enable GitHub Actions failure notifications for the maintainer.
- If a draft upload fails, check for an incomplete draft before rerunning. Keep published tags intact.
- If the public download or feed update fails, the previous feed stays current.
  If the first feed is missing, run the workflow again with **Publish** selected to recover the pending release.
  For later releases, the next scheduled run can retry the update.
  Check any conflicting hashes or multiple pending tags before proceeding.
- Check the workflow and release dates monthly. GitHub can
  [disable scheduled runs after 60 days of inactivity](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows).
  Re-enable the workflow in Actions and start a manual run to catch up.

## Add a provider

Use [IP2Location](ip2location/publish.py) as an example. Give each provider its own workflow, download credentials, archive checks, schedule and notices.
Configure the [shared publisher](publisher/release.py) with a unique provider name. It uses that name for the tag prefix and feed directory.

For Pages, add the provider name and display title to `PROVIDERS` in [pages/build.py](pages/build.py).
Keep [notice.html](ip2location/notice.html) beside the provider's `NOTICE.md` and update both when the attribution changes.
In the [Pages workflow](.github/workflows/pages.yml), add the provider directory to `push.paths` and the workflow name to `workflow_run.workflows`.

Pass the configured publisher to [main](publisher/cli.py) for the `check` and `publish` commands.
If the vendor requires an authorization header, pass a `Request` to [download](publisher/files.py).
The downloader sends the header only on the first request.
List any vendor query parameters that carry credentials in `credential_fields`.
The downloader rejects redirects that repeat those names or their original values.
It also checks for the vendor token, authorization value and decoded Basic password.
For Basic authentication, it rejects the username as a complete path segment, query name or query value.

Set `cutoff` and `alert_cutoff` for each edition. Both functions take the edition key and the current UTC time.
Return the earliest acceptable build time in Unix seconds. The first feed requires every edition to meet its cutoff.
The alert cutoff determines when a late build fails the check.

Create a [Database](publisher/mmdb.py) with the expected MMDB type and lookup kind (`city` or `asn`).
Check the archive and its notices. Pass the archive path, MMDB bytes and UTC time to `Database.inspect`.
Use the [shared fixtures](tests/fixtures.py) for offline tests. The [example provider](tests/test_publisher.py) uses separate schedules and compressed tar archives.

Check redistribution and retention terms before publishing. Confirm that the provider permits immutable releases.

## Check the publisher locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). The tests generate small MMDB files and simulate GitHub releases.

```sh
uv sync --locked --python 3.13
uv run --no-sync ruff check
uv run --no-sync ty check --error-on-warning
uv run --no-sync python -m unittest discover -s tests -v
```

## Database license

GeoMetrikks GeoIP uses the IP2Location LITE database for [IP geolocation](https://www.ip2location.com).
GeoMetrikks GeoIP uses the IP2Location LITE ASN database for [autonomous system lookup](https://www.ip2location.com).

Copyright © Hexasoft Development Sdn. Bhd. Both IP2Location archives remain unchanged.
The [IP2Location terms](https://www.ip2location.com/lite-terms) identify both MMDBs as
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
Keep the [attribution](ip2location/NOTICE.md), copyright and license notices when you redistribute the files.

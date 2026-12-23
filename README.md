# unfbackup

[![GitHub Releases](https://img.shields.io/github/v/release/octivi/unfbackup?sort=semver)](https://github.com/octivi/unfbackup/releases)
[![License: MIT](https://img.shields.io/github/license/octivi/unfbackup)](https://choosealicense.com/licenses/mit/)
[![Conventional Commits](https://img.shields.io/badge/Conventional%20Commits-1.0.0-yellow.svg)](https://conventionalcommits.org/)
[![Semantic Versioning](https://img.shields.io/badge/SemVer-2.0.0-blue)](https://semver.org/spec/v2.0.0.html)

`unfbackup` is a small Python tool that logs in to a UniFi OS controller, downloads the controller
backup file, and stores it in a destination directory.

It can be installed as a [Debian package](#debian-package), run directly with Python, in Docker,
through Docker Compose, or from a systemd timer. It prints the path after saving the backup. If
logout then fails, it reports the error and exits with status `1`. Run `python unfbackup.py --help`
for usage and required environment variables.

## Tested Versions

The script has been tested on CloudKey Gen 2 with:

- UniFi OS UCK G2: `5.0.16`-`6.1.7`
- UniFi Network: `10.3.58`-`11.1.67`

## Debian package

Releases include an architecture-independent `.deb` package for Debian 12 and 13 and Ubuntu 24.04
and 26.04 LTS. It uses the system Python and libraries supplied by APT.

Choose a release tag that provides a Debian package, download and verify the package, then install
it using APT.

```sh
release_tag=vX.Y.Z
release_url="https://github.com/octivi/unfbackup/releases/download/${release_tag}"
package="unfbackup_${release_tag#v}-1_all.deb"
curl -fsSLO "${release_url}/${package}" \
  && curl -fsSLO "${release_url}/${package}.sha256sum" \
  && sha256sum -c "${package}.sha256sum" \
  && sudo apt install "./${package}"
```

The package installs `/usr/bin/unfbackup`, the systemd units and a configuration file at
`/etc/unfbackup/unfbackup.conf` (readable only by root). Edit the configuration with your controller
details. Set exactly one password source and keep `UNFBACKUP_DEST_DIR=/var/lib/unfbackup` to match
the service's writable directory. systemd creates that directory with mode `0700` on the first run.
See [Configuration](#configuration) for optional settings.

```sh
sudoedit /etc/unfbackup/unfbackup.conf
sudo systemctl start unfbackup.service
sudo journalctl -u unfbackup.service
```

After verifying that the first backup succeeded, activate the timer for automatic daily backups. The
timer is initially disabled.

```sh
sudo systemctl enable --now unfbackup.timer
systemctl list-timers unfbackup.timer
```

Install a newer `.deb` using the same `apt install` command to update the package. Local
configuration and backups are preserved. `sudo apt remove unfbackup` removes the application and
stops the timer while retaining the configuration. `sudo apt purge unfbackup` also removes the
packaged configuration; existing backups in `/var/lib/unfbackup` are retained in both cases.

### Migrating from a manual systemd installation

If you previously followed the [manual systemd instructions](#systemd), stop and disable the old
timer, stop the service, and archive the manually installed units from `/etc/systemd/system/` before
installing the Debian package. Those units take precedence over the packaged units. Reload systemd
after moving them. Transfer the settings from `/opt/unfbackup/.env` to
`/etc/unfbackup/unfbackup.conf`, update the destination to `/var/lib/unfbackup`, and review any
custom systemd drop-ins and password or CA certificate paths. The old backups remain in
`/var/backups/unfbackup` and can be copied to the new destination if needed.

## Quick Start

You need a Unix-like system with Python 3.11 or newer, virtual environment support, and a UniFi OS
account with the `Super Admin` role to create and download backups. The download commands use
`curl`, `sha256sum` and `tar`.

Download the release archive, verify its checksum and extract it. If you already have a source
checkout, continue with the virtual environment setup below. Releases v1.0.0 through v1.0.2 use the
`.sha256` checksum extension. Later releases use `.sha256sum`.

```sh
release_tag=v2.0.0
archive="unfbackup-${release_tag}.tar.gz"
release_url="https://github.com/octivi/unfbackup/releases/download/${release_tag}"
checksum_extension=sha256sum
case "$release_tag" in
  v1.0.0|v1.0.1|v1.0.2) checksum_extension=sha256 ;;
esac
curl -fsSLO "${release_url}/${archive}" \
  && curl -fsSLO "${release_url}/${archive}.${checksum_extension}" \
  && sha256sum -c "${archive}.${checksum_extension}" \
  && tar -xzf "${archive}" \
  && cd "unfbackup-${release_tag}"
```

Create a virtual environment and install dependencies:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create the destination directory and run one backup with your controller details.

```sh
mkdir -p backup

UNFBACKUP_USERNAME='user' \
UNFBACKUP_PASSWORD='secret' \
UNFBACKUP_CONTROLLER_URL='https://controller.example.com' \
UNFBACKUP_DEST_DIR="$PWD/backup" \
.venv/bin/python unfbackup.py
```

On success, the script prints the saved backup path, for example
`/home/user/unfbackup/backup/2026.12.19-120000-controller.unf`. For password files, custom
certificates and other settings, see [Configuration](#configuration).

## Upgrading from 1.x

1. Check that the host runs a Unix-like system with Python 3.11 or newer. Preserve your existing
   `.env` when updating the source or extracting the new release. For direct runs, recreate the
   virtual environment if needed and install the pinned packages from `requirements.txt` as in
   [Quick Start](#quick-start). If using systemd, follow the updated [installation steps](#systemd)
   to update the application, dependencies and units, including the service timeout.
2. Review [Configuration](#configuration) against `.env.example`. Use a direct HTTPS controller URL
   with a valid host and optional port, without credentials, queries, fragments or redirects.
   Configure [TLS verification](#tls-certificates) and exactly one of `UNFBACKUP_PASSWORD` or
   `UNFBACKUP_PASSWORD_FILE`. Downloads require a nonblank `Filename` header in both naming modes
   and reject text, XHTML and JSON responses. Login and download have a combined 9-minute time
   limit, with a separate minute for logout. Remove any extra command-line arguments from scripts
   that invoke the client.
3. Check [Backup files](#backup-files). Automatic filenames require a filesystem supporting hard
   links and preserve earlier backups on name collisions. Setting `UNFBACKUP_DEST_FILENAME` to a
   valid single filename component replaces the preceding copy after a successful download. Verify
   host directory write permissions for the runtime UID/GID in [Docker](#docker) or
   [Docker Compose](#docker-compose). For the [scheduler](#scheduler), use a positive integer
   `UNFBACKUP_INTERVAL` with an optional `s`, `m`, `h` or `d` suffix and recreate the service with
   `docker compose up -d --build --force-recreate scheduler`. Automatic resumption after a Docker
   daemon or host restart continues to work as in 1.x.
4. Update release download scripts to use the `.sha256sum` checksum extension instead of `.sha256`.
   Only 2.x receives [security updates](SECURITY.md). Run and verify your first backup using a
   separate destination directory before switching your scheduled backups to the new version.

## Configuration

Set the following environment variables.

- `UNFBACKUP_USERNAME` and exactly one nonempty password source (`UNFBACKUP_PASSWORD` or
  `UNFBACKUP_PASSWORD_FILE`).
- `UNFBACKUP_CONTROLLER_URL`, an `https://` URL with a host and optional port (1–65535).
- `UNFBACKUP_DEST_DIR`, an existing, writable backup directory.

Enclose IPv6 addresses in brackets, for example `https://[2001:db8::1]:8443`. Credentials, query
strings and fragments are forbidden in the controller URL. A reverse proxy path prefix is supported.
For example, `https://controller.example.com/unifi` sends the login request to
`/unifi/api/auth/login`, with download and logout under the same prefix. The trailing slash is
optional.

`UNFBACKUP_PASSWORD_FILE` specifies a readable UTF-8 file containing the password. One trailing LF
or CRLF line ending is removed, with all other characters (including spaces) preserved. Missing
credentials, conflicting settings and unreadable or empty password files cause an error before
contacting the controller. Keep password files accessible only to the account that needs them.

The destination depends on how you run the script.

| Setting or path        | Meaning                                                                                 |
| ---------------------- | --------------------------------------------------------------------------------------- |
| `UNFBACKUP_DEST_DIR`   | Python's backup directory, for example `$PWD/backup` for a direct run.                  |
| `UNFBACKUP_OUTPUT_DIR` | Host directory mounted by Docker Compose (default `./backup`).                          |
| `/backup`              | Container destination. Use `UNFBACKUP_DEST_DIR=/backup`; Compose sets it automatically. |

### Backup files

When `UNFBACKUP_DEST_FILENAME` is unset or empty, backups use the basename from the controller's
`Filename` header with a `YYYY.MM.DD-HHMMSS-` prefix. If the name is already taken, a numeric suffix
(for example `-1` before `.unf`) is added or incremented. To use a fixed filename, set
`UNFBACKUP_DEST_FILENAME` to a single filename component (for example `unifi-backup.unf`). The
controller's `Filename` header must be present and nonblank in both modes. With a fixed filename,
only the configured value determines the local filename. The filename used must contain
non-whitespace characters, exclude control characters and line breaks, and cannot be `.` or `..`.

Backup files have owner-only permissions. A download must return HTTP 200 without a Content-Range
header, contain nonempty data, and have no `text/*`, XHTML or JSON media type. The client requests
uncompressed data and also supports gzip-encoded responses, checking their integrity during
decompression. Other content encodings are rejected. The client also checks the transfer length when
Content-Length is available. With a fixed filename, an existing backup is atomically replaced only
after these checks and a successful write. Automatic filenames use hard links to publish complete
backups without overwriting existing files, including during concurrent runs, so the destination
filesystem must support hard links. Binary responses without a declared length are supported. These
checks cannot establish the validity or restorability of the backup archive itself.

HTTP requests use a 10-second connection timeout and a 60-second read inactivity timeout. A separate
9-minute elapsed-time limit covers login and backup download, even while data keeps arriving. If
login succeeded, logout is attempted with its own 60-second elapsed-time limit. The combined budget
is 10 minutes, with cleanup on timeout. An interrupted download preserves any existing backup and
removes its temporary file. The elapsed-time limits use Unix signals.

### TLS certificates

TLS certificate verification is enabled by default. For a controller using a private CA or a
self-signed certificate, set `REQUESTS_CA_BUNDLE` to the path of a readable PEM file containing the
trusted CA certificate(s) or the trusted self-signed certificate. Requests uses this bundle for
certificate verification, including hostname checks. `CURL_CA_BUNDLE` is also supported by Requests
as a fallback when `REQUESTS_CA_BUNDLE` is unset or empty. The path must be accessible to the user
running the backup, including when configured in the systemd environment file.

Set `UNFBACKUP_ALLOW_INSECURE_TLS` to `1`, `true`, or `yes` to disable TLS certificate verification.
This lowers connection security and emits a warning on stderr once per run. Combining this option
with a nonempty `REQUESTS_CA_BUNDLE` or `CURL_CA_BUNDLE` causes a configuration error.

### Using an environment file

You can edit a copy of `.env.example` and load its settings from `.env` for a single local run. Set
`UNFBACKUP_DEST_DIR` to your existing backup directory.

```sh
(set -a && . ./.env && .venv/bin/python unfbackup.py)
```

Source only a trusted `.env` file, as the shell executes its contents inside the subshell and
exports its variables for the Python process. The program itself does not look for a `.env` file.
Use single quotes to preserve spaces and dollar signs literally, for example
`UNFBACKUP_PASSWORD='a $b  '`.

## Docker

GitHub Actions publishes the image to GitHub Container Registry for `linux/amd64` and `linux/arm64`
when a release tag is pushed. Set `release_tag` to the tag from your chosen release's `docker pull`
command.

To build the image locally, run this command from a source checkout or extracted release archive.

```sh
docker build -t unfbackup .
```

For a local build, use `unfbackup` as the image name in the following `docker run` command.

On Linux, create the backup directory as your regular user and run the container with your host
UID/GID. This also works with the published GHCR image without rebuilding it.

```sh
release_tag=v2.0.0
mkdir -p backup
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -e UNFBACKUP_USERNAME='user' \
  -e UNFBACKUP_PASSWORD='secret' \
  -e UNFBACKUP_CONTROLLER_URL='https://controller.example.com' \
  -e UNFBACKUP_DEST_DIR='/backup' \
  -v "$PWD/backup:/backup" \
  "ghcr.io/octivi/unfbackup:${release_tag}"
```

By default, the image runs as the non-root user `unfbackup` with UID/GID `10001:10001`. To use that
identity, prepare a dedicated host directory owned by those numeric IDs:

```sh
sudo install -d -o 10001 -g 10001 -m 0700 backup-service
```

Omit `--user` from the preceding `docker run` command and mount `"$PWD/backup-service:/backup"`. The
host directory must be writable by the UID/GID used to run the container. For a custom CA, add
`-v "$PWD/controller-ca.pem:/etc/unfbackup-ca.pem:ro"` and
`-e REQUESTS_CA_BUNDLE=/etc/unfbackup-ca.pem` to the `docker run` command. The CA file must be
readable by the container user.

## Docker Compose

From a source checkout or extracted archive on Linux, prepare `.env` with your local UID/GID. This
initializes the file only on the first run.

```sh
if [ ! -e .env ]; then
  (
    umask 077
    cp .env.example .env &&
      printf 'UNFBACKUP_UID=%s\nUNFBACKUP_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
  )
fi
```

Edit `.env` to set the controller URL and credentials. Compose uses `UNFBACKUP_UID` and
`UNFBACKUP_GID` when running the container (default `10001:10001`). If you already have a `.env`,
set or update these values to match `id -u` and `id -g` if you want to run as your local user. Use
numeric values, since Compose does not evaluate command substitutions in `.env`. After changing the
IDs, adjust the host directory permissions and recreate the container. The image retains its own
`unfbackup` account, so a process running with a different UID may have no account name.

Create the host directory specified by `UNFBACKUP_OUTPUT_DIR`, `./backup` by default, before
building and running. The bind mount must be writable by the runtime UID/GID, regardless of the
ownership of `/backup` in the image.

```sh
mkdir -p backup
docker compose build
docker compose run --rm unfbackup
```

### Scheduler

Run the same one-shot backup command repeatedly with the scheduler service.

```sh
docker compose up -d scheduler
docker compose logs -f scheduler
```

`UNFBACKUP_INTERVAL` defaults to `1d` when unset or empty and must be a positive integer in seconds,
optionally followed by `s` (seconds), `m` (minutes), `h` (hours), or `d` (days), for example `30m`
or `2h`. The first backup starts immediately. The interval starts after each attempt finishes,
including failed backups. An invalid interval exits with status `2` before contacting the
controller. At startup, the scheduler also requires exactly one nonempty password source
(`UNFBACKUP_PASSWORD` or `UNFBACKUP_PASSWORD_FILE`), including settings from Compose overrides.
Missing or conflicting sources cause an exit with status `2` before the first backup attempt. A
failed download or other failed client attempt is followed by the configured wait. The scheduler
uses `unless-stopped` to resume automatically after a Docker daemon or host restart unless an
administrator has stopped it. Invalid settings may cause repeated container restarts. Stop the
service with `docker compose stop scheduler`, correct the settings in `.env` and recreate it. Use
the same command to apply the updated configuration to an existing scheduler after upgrading.

```sh
docker compose up -d --build --force-recreate scheduler
```

On hosts with systemd or cron, you can also schedule `docker compose run --rm unfbackup` for
one-shot backups.

### Custom CA

To use a custom CA in Compose, place the PEM file at `./controller-ca.pem` and create
`compose.override.yml` alongside `compose.yml` with the following content. Compose loads this
override automatically for both services. The CA file must be readable by the container user.

```yaml
services:
  unfbackup: &custom-ca
    environment:
      REQUESTS_CA_BUNDLE: /etc/unfbackup-ca.pem
    volumes:
      - ./controller-ca.pem:/etc/unfbackup-ca.pem:ro
  scheduler: *custom-ca
```

### Secrets

To use [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), remove
`UNFBACKUP_PASSWORD` from `.env` and your shell environment. Store the password in a file outside
the source checkout, for example `../unfbackup-password`, with mode `0600` and ownership matching
the container's runtime UID/GID. Add the following to `compose.override.yml` (merge the service
settings if you also use a custom CA).

```yaml
secrets:
  controller_password:
    file: ../unfbackup-password

services:
  unfbackup: &password-secret
    environment:
      UNFBACKUP_PASSWORD_FILE: /run/secrets/controller_password
    secrets:
      - controller_password
  scheduler: *password-secret
```

Compose mounts the secret file read-only for both services. The scheduler checks which password
source is configured at startup. The Python client validates the password source and reads the
password file on each backup attempt, allowing password rotation. If setting
`UNFBACKUP_PASSWORD_FILE` directly in `.env`, use the path inside the container and make the file
available there.

## systemd

The service has an 11-minute startup timeout, leaving time for cleanup after the script's 10-minute
operation budget.

From a source checkout or extracted release package, use the following commands to install the
application and the ready-to-use systemd units at their configured paths.

```sh
id -u unfbackup >/dev/null 2>&1 || sudo useradd --system --home-dir /opt/unfbackup --shell /usr/sbin/nologin unfbackup
sudo install -d -o root -g root -m 0755 /opt/unfbackup
sudo install -d -o unfbackup -g unfbackup -m 0700 /var/backups/unfbackup
sudo install -o root -g root -m 0755 unfbackup.py /opt/unfbackup/unfbackup.py
sudo sh -c 'umask 022; python3 -m venv /opt/unfbackup/.venv && /opt/unfbackup/.venv/bin/pip install -r requirements.txt'
if ! sudo test -e /opt/unfbackup/.env; then
  sudo install -o root -g root -m 0600 .env.example /opt/unfbackup/.env
fi
sudo chown root:root /opt/unfbackup/.env
sudo chmod 0600 /opt/unfbackup/.env
sudo install -m 0644 systemd/unfbackup.service /etc/systemd/system/unfbackup.service
sudo install -m 0644 systemd/unfbackup.timer /etc/systemd/system/unfbackup.timer
sudo systemctl daemon-reload
```

The installation directory `/opt/unfbackup`, script, virtual environment and configuration are owned
by root. The `unfbackup` service user owns the backup directory (mode `0700`). systemd reads the
root-only configuration file (mode `0600`) and passes its variables to the service. Repeat the
installation commands to update the application while preserving the existing configuration.

Run `sudoedit /opt/unfbackup/.env` to set the controller URL and credentials. Keep
`UNFBACKUP_DEST_DIR=/var/backups/unfbackup` to match the service's writable directory. See
[Configuration](#configuration) for optional settings.

### systemd credentials

To use
[systemd credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#LoadCredential=ID%5B:PATH%5D),
remove `UNFBACKUP_PASSWORD` and any `UNFBACKUP_PASSWORD_FILE` setting from `/opt/unfbackup/.env`.
Store the password in `/opt/unfbackup/password` owned by `root:root` with mode `0600`. Run
`sudo systemctl edit unfbackup.service` and add:

```ini
[Service]
LoadCredential=controller_password:/opt/unfbackup/password
Environment=UNFBACKUP_PASSWORD_FILE=%d/controller_password
```

systemd loads the credential into a read-only directory accessible to the service user. The `%d`
specifier resolves to that directory. Run `sudo systemctl daemon-reload` after editing the unit.

### Run backups

Run once manually and check the service log.

```sh
sudo systemctl start unfbackup.service
sudo journalctl -u unfbackup.service
```

Enable the timer for automatic backups.

```sh
sudo systemctl enable --now unfbackup.timer
```

## Controller API Details

The script uses fixed UniFi OS controller paths:

- login: `POST /api/auth/login`
- download: `GET /api/backup/download`
- logout: `POST /api/auth/logout`
- login body: `{"username":"...","password":"..."}`
- logout CSRF: `X-CSRF-Token` returned by login and sent to the logout request

## Developer tools

Install the pinned development tools with [mise](https://mise.jdx.dev/).

```bash
mise install
```

`mise install` also installs the [Lefthook](https://lefthook.dev/) Git hooks for the repository,
including linked worktrees. The pre-commit hook runs all linters, and the pre-push hook runs all
linters and functional tests. Keep `mise` on your `PATH` when running Git.

Run the same checks as GitHub Actions manually:

```bash
mise run lint
mise run test
mise run check
```

The full functional suite requires a running Docker daemon with Docker Compose. CI runs Python unit
tests on both supported Python versions and on the system Python and APT libraries from Debian 12,
Debian 13, Ubuntu 24.04 and Ubuntu 26.04. It also builds the Debian source and binary packages,
checks them with Lintian, and tests package installation, reinstallation and removal on all four
distributions. Run only the unit tests with `mise run test:unit` or the Docker and manual systemd
installation tests with `mise run test:installation`.

## Dependency updates

The Python script supports Python 3.11 and newer stable Python 3 releases through the version pinned
in `mise.toml`. CI tests the oldest supported minor version and the pinned version used by the
Docker image.

Runtime packages (including transitive dependencies) are pinned in `requirements.txt`. Dependabot
checks those packages, GitHub Actions and the Docker base image digest weekly. The `mise-upgrade`
workflow checks development tools weekly and opens a pull request with updated pins in `mise.toml`.
When Python changes, it also updates the version and digest in `Dockerfile` in the same pull
request. CI checks that both Python pins match.

The Debian package declares its system dependencies in `debian/control`. Its compatibility tests use
the versions available from the distribution repositories, including security updates.

## Releasing

Release tags must use the stable `vX.Y.Z` format, with non-negative integers and no leading zeros
(for example, `v1.3.0` or `v0.1.0`). Prerelease and build metadata suffixes are rejected.

Start on `main` with the commits you want to release. Add a dated entry at the top of
[CHANGELOG.md](CHANGELOG.md) using the version without the `v` prefix. For tag `v1.3.0`, use
`## [1.3.0] - YYYY-MM-DD`, replace `YYYY-MM-DD` with the release date, and add this link reference
at the end of the changelog.

```markdown
[1.3.0]: https://github.com/octivi/unfbackup/releases/tag/v1.3.0
```

Validate the new changelog entry before preparing the release.

```bash
./scripts/release --check-changelog v1.3.0
```

This checks the tag format and whether the changelog starts with a unique, dated release entry
matching the requested tag and containing release notes, plus exactly one visible link reference to
that release. You can run this check with pending working-tree changes. The full release also checks
the branch and working tree. Commit or set aside changes to other files before publishing.

```bash
./scripts/release v1.3.0
```

The script updates the release tags in the README examples, formats `README.md` and `CHANGELOG.md`
using `scripts/prettify` (Prettier from `mise.toml`), and records them together in a single release
commit, `chore: release v1.3.0`. It creates an annotated tag on that commit and pushes `main` and
the tag to `origin` atomically. If formatting, committing, tagging or pushing fails, resolve the
error and rerun the same command. The script accepts pending generated README updates for that tag
and reuses an existing release commit or annotated tag when possible. A retry with an existing tag
requires a clean working tree, an annotated tag pointing to the current commit on `main`, the
release commit subject shown above, and README release examples already updated to the requested
tag.

The tag push starts the [Release workflow](.github/workflows/release.yml). It runs the
[Tests workflow](.github/workflows/tests.yml) on the tagged commit and checks the tag and changelog
using the same rules as the release script, including for tags pushed manually. It also generates
and formats the release notes from the changelog. Both the tests and preparation of non-empty
release notes must succeed before it publishes the Docker image. The push to `main` can trigger its
own checks in parallel.

Verify that it publishes the tagged image to GHCR for `linux/amd64` and `linux/arm64` and then uses
the prepared release notes to create a
[GitHub release](https://github.com/octivi/unfbackup/releases) with those notes, `unfbackup.py`, the
`unfbackup-<tag>.tar.gz` archive, `unfbackup_<version>-1_all.deb`, and a `.sha256sum` checksum file
for each artifact. The Debian package is built in Debian 13, with its version derived from the
release tag, and validated on all four supported Debian and Ubuntu releases before publication.

## License

All content is provided under the terms of [The MIT License](LICENSE).

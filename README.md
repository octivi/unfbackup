# unfbackup

[![GitHub Releases](https://img.shields.io/github/v/release/octivi/unfbackup?sort=semver)](https://github.com/octivi/unfbackup/releases)
[![License: MIT](https://img.shields.io/github/license/octivi/unfbackup)](https://choosealicense.com/licenses/mit/)
[![Conventional Commits](https://img.shields.io/badge/Conventional%20Commits-1.0.0-yellow.svg)](https://conventionalcommits.org/)
[![Semantic Versioning](https://img.shields.io/badge/SemVer-2.0.0-blue)](https://semver.org/spec/v2.0.0.html)

`unfbackup` is a small Python tool that logs in to a UniFi OS controller, downloads the controller
backup file, and stores it in a destination directory.

It can be run directly with Python, in Docker, through Docker Compose, or from a systemd timer. It
prints the path after saving the backup. If logout then fails, it reports the error and exits with
status `1`.

## Tested Versions

The script has been tested on CloudKey Gen 2 with:

- UniFi OS UCK G2: `5.0.16`-`6.1.7`
- UniFi Network: `10.3.58`-`11.1.67`

## Quick Start

The Python script supports Python 3.11 and newer stable Python 3 releases through the version
pinned in `mise.toml`. CI tests the oldest supported minor version and the pinned version used
by the Docker image.

The configured UniFi OS user must have the `Super Admin` role. Accounts with lower privileges cannot
create and download the controller backup.

Download the release archive, verify its checksum and extract it. If you already have a source
checkout, continue with the virtual environment setup below.

```sh
release_tag=v1.0.2
curl -fsSLO "https://github.com/octivi/unfbackup/releases/download/${release_tag}/unfbackup-${release_tag}.tar.gz" \
  && curl -fsSLO "https://github.com/octivi/unfbackup/releases/download/${release_tag}/unfbackup-${release_tag}.tar.gz.sha256" \
  && sha256sum -c "unfbackup-${release_tag}.tar.gz.sha256" \
  && tar -xzf "unfbackup-${release_tag}.tar.gz" \
  && cd "unfbackup-${release_tag}"
```

Create a virtual environment and install dependencies:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create the destination directory and run one backup:

```sh
mkdir -p backup

UNFBACKUP_USERNAME='user' \
UNFBACKUP_PASSWORD='secret' \
UNFBACKUP_CONTROLLER_URL='https://controller.example.com' \
UNFBACKUP_DEST_DIR="$PWD/backup" \
.venv/bin/python unfbackup.py
```

`UNFBACKUP_CONTROLLER_URL` must be an `https://` URL with a host and an optional port (1–65535).
IPv6 addresses must be enclosed in brackets, for example `https://[2001:db8::1]:8443`.
Credentials, query strings, and fragments are forbidden in the URL. Use the separate username and
password variables for authentication. A reverse proxy path prefix is supported. For example,
`https://controller.example.com/unifi` sends the login request to `/unifi/api/auth/login`, with
download and logout under the same prefix. The trailing slash is optional.
The destination directory must already exist.
Backup filenames come from the controller's `Filename` header and are saved with a
`YYYY.MM.DD-HHMMSS-` prefix unless `UNFBACKUP_DEST_FILENAME` is set. If an automatic name is
already taken, a numeric suffix (for example `-1` before `.unf`) is added or incremented until
the backup can be published atomically without overwriting an existing file.

## Configuration

Required variables:

```sh
UNFBACKUP_USERNAME='user'
UNFBACKUP_PASSWORD='secret'
UNFBACKUP_CONTROLLER_URL='https://controller.example.com'
UNFBACKUP_DEST_DIR='/var/backups/unfbackup'
```

Provide exactly one nonempty password source: `UNFBACKUP_PASSWORD` or
`UNFBACKUP_PASSWORD_FILE`. The latter specifies a readable UTF-8 file containing the password.
One trailing LF or CRLF line ending is removed, with all other characters (including spaces)
preserved. Missing credentials, conflicting settings and unreadable or empty password files
cause an error before contacting the controller. Keep password files accessible only to the
account that needs them.

Optional variables:

```sh
# UNFBACKUP_DEST_FILENAME='unifi-backup.unf'
# REQUESTS_CA_BUNDLE='/path/to/controller-ca.pem'
# UNFBACKUP_ALLOW_INSECURE_TLS='1'
```

Set `UNFBACKUP_DEST_FILENAME` to store the backup under a fixed file name inside
`UNFBACKUP_DEST_DIR`. The value must be a single filename component. With a fixed filename,
the controller's `Filename` header is ignored. An unset or empty value selects timestamped
naming and requires a usable basename from the controller's `Filename` header. The filename
used must contain non-whitespace characters, exclude control characters and line breaks, and
cannot be `.` or `..`.

Backup files have owner-only permissions. A download must return HTTP 200 without a Content-Range
header, contain nonempty data, and have no HTML or JSON media type.
The client requests uncompressed data and also supports gzip-encoded responses, checking their
integrity during decompression. Other content encodings are rejected. The client also checks the
transfer length when Content-Length is available. With a fixed filename, an existing backup is
atomically replaced only after these checks and a successful write. Automatic filenames use hard
links to publish complete backups without overwriting existing files, including during concurrent
runs, so the destination filesystem must support hard links. Binary responses without a declared
length are supported.
These checks cannot establish the validity or restorability of the backup archive itself.

HTTP requests use a 10-second connection timeout and a 60-second read inactivity timeout.
A separate 9-minute elapsed-time limit covers login and backup download, even while data keeps
arriving. If login succeeded, logout is attempted with its own 60-second elapsed-time limit.
The combined budget is 10 minutes, with cleanup on timeout. An interrupted download preserves
any existing backup and removes its temporary file. The elapsed-time limits use Unix signals
and require running the Python script on a Unix-like system.

TLS certificate verification is enabled by default. For a controller using a private CA or a
self-signed certificate, set `REQUESTS_CA_BUNDLE` to the path of a readable PEM file containing the
trusted CA certificate(s) or the trusted self-signed certificate. Requests uses this bundle for
certificate verification, including hostname checks. `CURL_CA_BUNDLE` is also supported by Requests
as a fallback when `REQUESTS_CA_BUNDLE` is unset or empty. The path must be accessible to the
user running the backup, including when configured in the systemd environment file.

Set `UNFBACKUP_ALLOW_INSECURE_TLS` to `1`, `true`, or `yes` to disable TLS certificate verification.
This lowers connection security and emits a warning on stderr once per run. Combining this option
with a nonempty `REQUESTS_CA_BUNDLE` or `CURL_CA_BUNDLE` causes a configuration error.

You can load variables from `.env` for a single local run:

```sh
(set -a; . ./.env; set +a; .venv/bin/python unfbackup.py)
```

`set -a` exports variables loaded from `.env`, so the Python process can read them from the
environment. The parentheses run the command in a subshell, so those variables do not stay in your
current shell session after the script exits.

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
release_tag=vX.Y.Z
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

By default, the image runs as the non-root user `unfbackup` with UID/GID `10001:10001`.
To use that identity, prepare a dedicated host directory owned by those numeric IDs:

```sh
sudo install -d -o 10001 -g 10001 -m 0700 backup-service
```

Omit `--user` from the preceding `docker run` command and mount `"$PWD/backup-service:/backup"`.
The host directory must be writable by the UID/GID used to run the container.
For a custom CA, add `-v "$PWD/controller-ca.pem:/etc/unfbackup-ca.pem:ro"` and
`-e REQUESTS_CA_BUNDLE=/etc/unfbackup-ca.pem` to the `docker run` command. The CA file must be
readable by the container user.

## Docker Compose

Create a `.env` file:

```sh
cp .env.example .env
```

Set the controller credentials in `.env`. For Compose, backups are written to `UNFBACKUP_OUTPUT_DIR`
on the host and mounted as `/backup` inside the container.

If you use a bind-mounted host directory, make sure it is writable by the container's runtime
UID/GID. Setting ownership for `/backup` in the Dockerfile only affects the image directory; a bind
mount replaces it with the host directory at runtime.

The easiest option is to run the container with your local UID/GID and create the backup directory
as your user. Compose uses these IDs both when building the local image and when running the
container. Use numeric values in `.env`; command substitutions such as `$(id -u)` are not
evaluated inside `.env` files.

```sh
mkdir -p backup
printf 'UNFBACKUP_UID=%s\nUNFBACKUP_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
docker compose build
```

Run one backup:

```sh
docker compose run --rm unfbackup
```

Run on a fixed interval as a Compose service:

```sh
docker compose up -d scheduler
docker compose logs -f scheduler
```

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

To use [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), remove
`UNFBACKUP_PASSWORD` from `.env` and your shell environment. Store the password in a file
outside the source checkout, for example `../unfbackup-password`, with mode `0600` and ownership
matching the container's runtime UID/GID. Add the following to `compose.override.yml`
(merge the service settings if you also use a custom CA).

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

Compose mounts the secret file read-only for both services. The Python client validates the
password source at the start of each backup attempt. If setting `UNFBACKUP_PASSWORD_FILE`
directly in `.env`, use the path inside the container and make the file available there.

The scheduler service runs the same one-shot backup command in a small loop. `UNFBACKUP_INTERVAL`
defaults to `1d` when unset or empty and must be a positive integer in seconds, optionally followed by `s`
(seconds), `m` (minutes), `h` (hours), or `d` (days), for example `30m` or `2h`.
The first backup starts immediately. The interval starts after each attempt finishes, including
failed backups. An invalid interval exits with status `2` before contacting the controller.
The scheduler uses `on-failure:3`, allowing at most three automatic restart attempts after an exit
with an error. After correcting `.env`, run `docker compose up -d scheduler` again. The scheduler
also needs to be started explicitly after a Docker daemon restart.

For production systems where you already have host-level systemd,
the cleaner option is usually to keep scheduling in a systemd timer or host cron and call
`docker compose run --rm unfbackup`. That keeps the application container one-shot and avoids
embedding a cron daemon inside it.

## systemd

The service has a 11-minute startup timeout, leaving time for cleanup after the script's
10-minute operation budget.

The shipped unit files are ready to use with these fixed paths:

- script: `/opt/unfbackup/unfbackup.py`
- virtualenv: `/opt/unfbackup/.venv`
- env file: `/opt/unfbackup/.env`
- service user: `unfbackup`
- backup directory: `/var/backups/unfbackup`

From a source checkout or extracted release package, install for systemd-based hosts:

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

The installation directory, script, virtual environment and configuration are owned by root.
The service account owns the backup directory (mode `0700`). systemd reads the
root-only configuration file (mode `0600`) and passes its variables to the service. Repeat the
installation commands to update the application while preserving the existing configuration.

Edit `/opt/unfbackup/.env` using `sudoedit /opt/unfbackup/.env`:

```sh
UNFBACKUP_USERNAME=user
UNFBACKUP_PASSWORD=secret
UNFBACKUP_CONTROLLER_URL=https://controller.example.com
UNFBACKUP_DEST_DIR=/var/backups/unfbackup
# UNFBACKUP_DEST_FILENAME=unifi-backup.unf
# REQUESTS_CA_BUNDLE=/path/to/controller-ca.pem
# UNFBACKUP_ALLOW_INSECURE_TLS=1
```

To use [systemd credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#LoadCredential=ID%5B:PATH%5D),
remove `UNFBACKUP_PASSWORD` and any `UNFBACKUP_PASSWORD_FILE` setting from
`/opt/unfbackup/.env`. Store the password in `/opt/unfbackup/password` owned by `root:root`
with mode `0600`. Run `sudo systemctl edit unfbackup.service` and add:

```ini
[Service]
LoadCredential=controller_password:/opt/unfbackup/password
Environment=UNFBACKUP_PASSWORD_FILE=%d/controller_password
```

systemd loads the credential into a read-only directory accessible to the service user.
The `%d` specifier resolves to that directory. Run `sudo systemctl daemon-reload` after
editing the unit.

Enable the timer:

```sh
sudo systemctl enable --now unfbackup.timer
```

Run once manually:

```sh
sudo systemctl start unfbackup.service
sudo journalctl -u unfbackup.service
```

The difference from an example template is that these unit files contain real installation paths.
They can be copied directly to `/etc/systemd/system/` when the files are installed as shown above.

## Controller API Details

The script uses fixed UniFi OS controller paths:

- login: `POST /api/auth/login`
- download: `GET /api/backup/download`
- logout: `POST /api/auth/logout`
- login body: `{"username":"...","password":"..."}`
- logout CSRF: `X-CSRF-Token` returned by login and sent to the logout request

## Dependency updates

Runtime packages (including transitive dependencies) are pinned in `requirements.txt`.
Dependabot checks those packages, GitHub Actions and the Docker base image digest weekly.
The `mise-upgrade` workflow checks development tools weekly and opens a pull request with
updated pins in `mise.toml`. When Python changes, it also updates the version and digest in
`Dockerfile` in the same pull request. CI checks that both Python pins match.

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

Commit or set aside changes to other files, then run the release script with the tag you want to
publish.

```bash
./scripts/release v1.3.0
```

The script first checks that the changelog starts with a unique, dated release entry matching the
requested tag and containing release notes. Use `./scripts/release --check-changelog v1.3.0` to
validate the entry independently. The script updates the release tags in the README examples and
records them together with any pending changelog changes in a single release commit,
`chore: release v1.3.0`. It creates an annotated tag on that commit and pushes `main` and the tag to
`origin` atomically. If committing, tagging or pushing fails, resolve the Git error and rerun the
same command. The script accepts pending generated README updates for that tag and reuses an
existing release commit or annotated tag when possible. A retry with an existing tag requires a
clean working tree, an annotated tag pointing to the current commit on `main`, the release commit
subject shown above, and README release examples already updated to the requested tag.

The tag push starts the [Release workflow](.github/workflows/release.yml). It runs the
[Tests workflow](.github/workflows/tests.yml) on the tagged commit and checks the tag and changelog
using the same rules as the release script, including for tags pushed manually. It also generates
and formats the release notes from the changelog. Both the tests and preparation of non-empty
release notes must succeed before it publishes the Docker image. The push to `main` can trigger
its own checks in parallel.

Verify that it publishes the tagged image to GHCR for `linux/amd64` and `linux/arm64` and then
uses the prepared release notes to create a
[GitHub release](https://github.com/octivi/unfbackup/releases) with those notes, `unfbackup.py`, the
`unfbackup-<tag>.tar.gz` archive, and a `.sha256` checksum file for each of the two artifacts.

## License

All content is provided under the terms of [The MIT License](LICENSE).

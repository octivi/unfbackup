#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT
#
# Part of the unfbackup UniFi OS controller backup project (https://github.com/octivi/unfbackup)
# Maintained by Octivi's DevOps team (https://octivi.com/devops)

import gzip
import os
import re
import shutil
import signal
import sys
import unicodedata
import warnings
import zlib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit

import requests
from urllib3.exceptions import HTTPError, InsecureRequestWarning
from urllib3.util import parse_url


CONNECT_TIMEOUT = 10
READ_TIMEOUT = 60
BACKUP_TIMEOUT = 9 * 60
LOGOUT_TIMEOUT = 60
CHUNK_SIZE = 64 * 1024
TRUTHY = {"1", "true", "yes"}


class BackupError(Exception):
    pass


@dataclass(frozen=True)
class BackupConfig:
    username: str
    password: str = field(repr=False)
    controller: str
    dest_dir: Path
    configured_filename: str | None
    verify_tls: bool


def env(name):
    value = os.environ.get(name)
    if not value:
        raise BackupError(f"missing required environment variable: {name}")
    return value


def read_password():
    password = os.environ.get("UNFBACKUP_PASSWORD")
    password_file = os.environ.get("UNFBACKUP_PASSWORD_FILE")
    if password and password_file:
        raise BackupError("set only one of UNFBACKUP_PASSWORD and UNFBACKUP_PASSWORD_FILE")
    if not password_file:
        if not password:
            raise BackupError("missing required environment variable: UNFBACKUP_PASSWORD or UNFBACKUP_PASSWORD_FILE")
        return password

    try:
        password = Path(password_file).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise BackupError("UNFBACKUP_PASSWORD_FILE must contain UTF-8 text") from None
    except (OSError, ValueError):
        raise BackupError("cannot read UNFBACKUP_PASSWORD_FILE; check the path and permissions") from None
    if password.endswith("\n"):
        password = password[:-1].removesuffix("\r")
    if not password:
        raise BackupError("UNFBACKUP_PASSWORD_FILE is empty")
    return password


def base_url(value):
    error = "UNFBACKUP_CONTROLLER_URL must be an https:// URL with a valid host and optional port"
    if "\\" in value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise BackupError(error)
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise BackupError(error) from None

    if parsed.scheme != "https" or not parsed.hostname:
        raise BackupError(error)
    if parsed.username is not None or parsed.password is not None:
        raise BackupError("UNFBACKUP_CONTROLLER_URL must not contain credentials")
    if "?" in value or "#" in value:
        raise BackupError("UNFBACKUP_CONTROLLER_URL must not contain a query or fragment")
    if parsed.netloc.endswith(":") or port == 0:
        raise BackupError(error)

    # Validate the authority with the same URL parser used for HTTP requests.
    try:
        host = parse_url(value).host
    except ValueError:
        raise BackupError(error) from None
    if not host or (":" not in host and not re.fullmatch(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.?", host)):
        raise BackupError(error)
    return value.rstrip("/") + "/"


def usable_filename(value):
    return (
        bool(value.strip())
        and value not in {".", ".."}
        and not any(unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in value)
    )


def dest_filename(value):
    if not value:
        return None
    if "/" in value or "\\" in value:
        raise BackupError("UNFBACKUP_DEST_FILENAME must be a file name, not a path")
    if not usable_filename(value):
        raise BackupError(
            "UNFBACKUP_DEST_FILENAME must be a file name (not blank, '.' or '..', "
            "and without control characters or line breaks)"
        )
    return value


def load_config():
    username = env("UNFBACKUP_USERNAME")
    password = read_password()
    controller = base_url(env("UNFBACKUP_CONTROLLER_URL"))
    dest_dir = Path(env("UNFBACKUP_DEST_DIR"))
    configured_filename = dest_filename(os.environ.get("UNFBACKUP_DEST_FILENAME", ""))
    verify_tls = os.environ.get("UNFBACKUP_ALLOW_INSECURE_TLS", "").lower() not in TRUTHY

    if not dest_dir.is_dir():
        raise BackupError(f"UNFBACKUP_DEST_DIR is not an existing directory: {dest_dir}")

    if not verify_tls and (os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")):
        raise BackupError("UNFBACKUP_ALLOW_INSECURE_TLS conflicts with REQUESTS_CA_BUNDLE or CURL_CA_BUNDLE")

    return BackupConfig(
        username=username,
        password=password,
        controller=controller,
        dest_dir=dest_dir,
        configured_filename=configured_filename,
        verify_tls=verify_tls,
    )


@contextmanager
def operation_timeout(seconds, operation):
    # A socket read timeout cannot interrupt a continuously flowing response.
    def expired(signum, frame):
        raise BackupError(f"{operation} exceeded its {seconds}-second time limit")

    previous_handler = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


@contextmanager
def request(session, method, url, **kwargs):
    try:
        with session.request(
            method, url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False, **kwargs
        ) as response:
            if not 200 <= response.status_code < 300:
                raise BackupError(f"{method} {url} failed: unexpected HTTP status {response.status_code}")
            yield response
    except (requests.RequestException, HTTPError) as error:
        raise BackupError(f"{method} {url} failed: {error}") from error


def login(session, config):
    with request(
        session,
        "POST",
        urljoin(config.controller, "api/auth/login"),
        json={"username": config.username, "password": config.password},
    ) as response:
        csrf_token = response.headers.get("X-CSRF-Token")
        if not csrf_token:
            raise BackupError("login response did not include X-CSRF-Token")
        return csrf_token


def logout(session, controller, csrf_token):
    with request(
        session,
        "POST",
        urljoin(controller, "api/auth/logout"),
        headers={"X-CSRF-Token": csrf_token},
    ):
        pass


def copy_backup_data(response, temporary_file):
    encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
    if encoding not in {"identity", "gzip", "x-gzip"}:
        raise BackupError(f"unsupported download Content-Encoding: {encoding}")

    # Read the encoded bytes so urllib3 checks the wire length. GzipFile also
    # verifies the gzip trailer, including the checksum and uncompressed size.
    response.raw.enforce_content_length = True
    response.raw.decode_content = False
    source = gzip.GzipFile(fileobj=response.raw) if encoding != "identity" else nullcontext(response.raw)
    try:
        with source as stream:
            shutil.copyfileobj(stream, temporary_file, length=CHUNK_SIZE)
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise BackupError(f"invalid gzip download response: {error}") from error


def publish_backup(temporary_path, output_path, *, replace_existing):
    if replace_existing:
        temporary_path.replace(output_path)
        return output_path

    candidate = output_path
    counter = 0
    while True:
        try:
            # Publish the complete file atomically, failing if the name is taken.
            os.link(temporary_path, candidate)
            return candidate
        except FileExistsError:
            counter += 1
            candidate = output_path.with_name(f"{output_path.stem}-{counter}{output_path.suffix}")


def save_backup(response, output_path, *, replace_existing):
    temporary_path = None
    try:
        with NamedTemporaryFile(
            dir=output_path.parent, prefix=".unfbackup-", delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            copy_backup_data(response, temporary_file)
            if temporary_file.tell() == 0:
                raise BackupError("download response did not include backup data")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        published_path = publish_backup(temporary_path, output_path, replace_existing=replace_existing)
        if replace_existing:
            temporary_path = None
        return published_path
    except (requests.RequestException, HTTPError):
        raise
    except OSError as error:
        raise BackupError(f"cannot save backup to {output_path}: {error.strerror or error}") from error
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def download_backup(session, controller, dest_dir, configured_filename):
    url = urljoin(controller, "api/backup/download")
    with request(session, "GET", url, stream=True, headers={"Accept-Encoding": "identity"}) as response:
        if response.status_code != 200:
            raise BackupError(f"download response returned unexpected HTTP status {response.status_code}")
        if "Content-Range" in response.headers:
            raise BackupError("download response included Content-Range")
        media_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if media_type in {
            "text/html", "application/xhtml+xml", "application/json", "text/json",
        } or media_type.endswith("+json"):
            raise BackupError(f"download response included unexpected Content-Type: {media_type}")

        if configured_filename:
            return save_backup(response, dest_dir / configured_filename, replace_existing=True)

        filename = response.headers.get("Filename")
        if not filename:
            raise BackupError("download response did not include Filename")

        # Preserve an empty or dot basename so it can be rejected as unusable.
        filename = os.path.basename(filename)
        if not usable_filename(filename):
            raise BackupError("download response included an unusable Filename")
        output_path = dest_dir / f"{datetime.now():%Y.%m.%d-%H%M%S}-{filename}"
        return save_backup(response, output_path, replace_existing=False)


def run_backup():
    config = load_config()

    with requests.Session() as session, warnings.catch_warnings():
        if not config.verify_tls:
            print("unfbackup: warning: TLS certificate verification is disabled", file=sys.stderr)
            warnings.simplefilter("ignore", InsecureRequestWarning)
        session.verify = config.verify_tls
        csrf_token = None
        output_path = None
        try:
            with operation_timeout(BACKUP_TIMEOUT, "backup"):
                csrf_token = login(session, config)
                output_path = download_backup(session, config.controller, config.dest_dir, config.configured_filename)
                print(output_path)
        finally:
            if csrf_token:
                try:
                    with operation_timeout(LOGOUT_TIMEOUT, "logout"):
                        logout(session, config.controller, csrf_token)
                except BackupError as error:
                    if output_path is not None:
                        raise BackupError(f"backup saved to {output_path}, but logout failed: {error}") from error
                    print(f"unfbackup: logout failed: {error}", file=sys.stderr)


def main(argv=()):
    if len(argv) == 1 and argv[0] in ("-h", "--help"):
        print(
            "Usage: unfbackup.py [-h | --help]\n\n"
            "Run a backup using environment variables:\n"
            "  UNFBACKUP_USERNAME\n"
            "  UNFBACKUP_PASSWORD or UNFBACKUP_PASSWORD_FILE (set exactly one)\n"
            "  UNFBACKUP_CONTROLLER_URL\n"
            "  UNFBACKUP_DEST_DIR\n\n"
            "Optional UNFBACKUP_DEST_FILENAME replaces an existing backup with that name."
        )
        return 0
    if argv:
        print("unfbackup: unexpected arguments; use --help for usage", file=sys.stderr)
        return 2
    try:
        run_backup()
    except (BackupError, OSError) as error:
        print(f"unfbackup: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

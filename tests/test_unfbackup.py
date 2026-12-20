# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT
#
# Part of the unfbackup UniFi OS controller backup project (https://github.com/octivi/unfbackup)
# Maintained by Octivi's DevOps team (https://octivi.com/devops)

import errno
import gzip
import json
import os
import signal
import ssl
import subprocess
import stat
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from unittest.mock import patch

import requests
from urllib3.response import HTTPResponse

import unfbackup


API_ENDPOINTS = {
    "login": ("POST", "api/auth/login"),
    "download": ("GET", "api/backup/download"),
    "logout": ("POST", "api/auth/logout"),
}


def response(status=200, headers=None, body=b""):
    return HTTPResponse(
        BytesIO(body),
        headers=headers,
        status=status,
        preload_content=False,
        enforce_content_length=False,
    )


class SlowStream(BytesIO):
    def read(self, size=-1):
        time.sleep(0.02)
        return super().read(size)


def slow_response(headers=None):
    return HTTPResponse(
        SlowStream(b"x" * (50 * unfbackup.CHUNK_SIZE)),
        status=200,
        headers=headers,
        preload_content=False,
    )


def expired_response():
    result = response(body=b"response")

    def expire(*args, **kwargs):
        # Exercise the operation's installed timeout handler without waiting.
        handler = signal.getsignal(signal.SIGALRM)
        if not callable(handler) or not signal.getitimer(signal.ITIMER_REAL)[0]:
            raise AssertionError("Operation alarm is not armed")
        handler(signal.SIGALRM, None)
        raise AssertionError("Operation alarm did not interrupt the response")

    result.read = expire
    return result


@contextmanager
def local_https_server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path == "/api/auth/login":
                self.send_response(200)
                self.send_header("X-CSRF-Token", "token")
                self.send_header("Set-Cookie", "session=test-session; Path=/; Secure")
                self.end_headers()
                return
            if self.path != "/api/auth/logout":
                self.send_error(404)
                return
            if self.headers.get("Cookie") != "session=test-session" or self.headers.get("X-CSRF-Token") != "token":
                self.send_error(403)
                return
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            if self.path != "/api/backup/download":
                self.send_error(404)
                return
            if self.headers.get("Cookie") != "session=test-session":
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Filename", "controller.unf")
            self.end_headers()
            self.wfile.write(b"new backup")

        def log_message(self, format, *args):
            pass

    with TemporaryDirectory() as certificates:
        ca = Path(certificates) / "ca.pem"
        key = Path(certificates) / "key.pem"
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
            "-keyout", str(key), "-out", str(ca),
        ], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(ca, key)
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                yield f"https://127.0.0.1:{server.server_port}", ca
            finally:
                server.shutdown()
                thread.join()


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.dest_dir = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.dest_dir / "backup.unf"
        self.output.write_bytes(b"previous backup")

        self.enterContext(patch.dict(os.environ, {
            "UNFBACKUP_USERNAME": "user",
            "UNFBACKUP_PASSWORD": "password",
            "UNFBACKUP_CONTROLLER_URL": "https://controller.example.com",
            "UNFBACKUP_DEST_DIR": str(self.dest_dir),
            "UNFBACKUP_DEST_FILENAME": self.output.name,
        }, clear=True))

    def run_main(self, argv=()):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = unfbackup.main(argv)
        self.assertNotIn("password", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def test_help_without_configuration(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(unfbackup, "load_config") as config:
            for flag in ("-h", "--help"):
                with self.subTest(flag=flag):
                    status, stdout, stderr = self.run_main([flag])
                    self.assertEqual((status, stderr), (0, ""))
                    for text in ("Usage:", "UNFBACKUP_USERNAME", "UNFBACKUP_PASSWORD",
                                 "UNFBACKUP_PASSWORD_FILE", "exactly one", "UNFBACKUP_CONTROLLER_URL",
                                 "UNFBACKUP_DEST_DIR", "UNFBACKUP_DEST_FILENAME", "replaces"):
                        self.assertIn(text, stdout)
            config.assert_not_called()
        self.assert_backup(b"previous backup")

    def test_unexpected_arguments_stop_before_configuration(self):
        with patch.object(unfbackup, "load_config") as config, patch.object(requests, "Session") as session:
            for argv in (["--dry-run"], ["argument-secret"], ["--help", "argument-secret"]):
                with self.subTest(argv=argv):
                    status, stdout, stderr = self.run_main(argv)
                    self.assertEqual((status, stdout), (2, ""))
                    self.assertIn("--help", stderr)
                    self.assertNotIn("argument-secret", stderr)
            config.assert_not_called()
            session.assert_not_called()
        self.assert_backup(b"previous backup")

    def test_command_line_entry_point(self):
        script = Path(unfbackup.__file__).resolve()
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(self.dest_dir / "missing-secret")
        for argv, status in ((["--help"], 0), (["--dry-run"], 2), (["argument-secret"], 2),
                             (["--help", "argument-secret"], 2)):
            with self.subTest(argv=argv):
                result = subprocess.run(
                    [sys.executable, str(script), *argv], capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn("argument-secret", result.stderr)
                if status == 0:
                    self.assertIn("Usage:", result.stdout)
                    self.assertEqual(result.stderr, "")
                else:
                    self.assertEqual(result.stdout, "")
                    self.assertIn("--help", result.stderr)
        self.assert_backup(b"previous backup")

    def run_backup(self, body, *, content_length=None, logout_status=200, download_status=200, headers=None):
        if headers is None:
            headers = {"Filename": "controller.unf"}
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        return self.run_requests(
            [
                response(headers={"X-CSRF-Token": "token"}),
                response(status=download_status, headers=headers, body=body),
                response(status=logout_status),
            ],
            ["login", "download", "logout"],
        )

    def run_requests(self, responses, expected_steps, *, controller="https://controller.example.com",
                     expected_password="password"):
        responses = iter(responses)
        steps = iter(expected_steps)

        def send(adapter, request, **kwargs):
            step = next(steps, None)
            if step is None:
                self.fail(f"Unexpected HTTP request: {request.method} {request.url}")
            method, path = API_ENDPOINTS[step]
            self.assertEqual((request.method, request.url), (method, f"{controller}/{path}"))
            self.assertEqual(kwargs["timeout"], (unfbackup.CONNECT_TIMEOUT, unfbackup.READ_TIMEOUT))
            self.assertTrue(kwargs["verify"])
            if step == "login":
                self.assertEqual(json.loads(request.body), {
                    "username": "user", "password": expected_password,
                })
            if step == "download":
                self.assertTrue(kwargs["stream"])
                self.assertEqual(request.headers["Accept-Encoding"], "identity")
            if step == "logout":
                self.assertEqual(request.headers["X-CSRF-Token"], "token")
            result = next(responses, None)
            self.assertIsNotNone(result, f"Missing response for {step}")
            if isinstance(result, requests.RequestException):
                raise result
            return adapter.build_response(request, result)

        with patch.object(requests.adapters.HTTPAdapter, "send", send):
            result = self.run_main()
        self.assertEqual(list(steps), [], "Missing HTTP requests")
        return result

    def assert_backup(self, content):
        self.assertEqual(self.output.read_bytes(), content)
        self.assertEqual(list(self.dest_dir.iterdir()), [self.output])

    def assert_failed_before_save(self, result, message):
        status, stdout, stderr = result
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn(message, stderr)
        self.assert_backup(b"previous backup")
        return stderr

    def test_load_config_without_session(self):
        os.environ["UNFBACKUP_PASSWORD"] = "config-secret"
        with patch.object(requests, "Session") as session:
            config = unfbackup.load_config()
            self.assertEqual(config.username, "user")
            self.assertEqual(config.password, "config-secret")
            self.assertEqual(config.controller, "https://controller.example.com/")
            self.assertEqual(config.dest_dir, self.dest_dir)
            self.assertEqual(config.configured_filename, self.output.name)
            self.assertTrue(config.verify_tls)
            self.assertNotIn("config-secret", repr(config))

            os.environ["UNFBACKUP_DEST_FILENAME"] = ""
            os.environ["UNFBACKUP_ALLOW_INSECURE_TLS"] = "YES"
            config = unfbackup.load_config()
            self.assertIsNone(config.configured_filename)
            self.assertFalse(config.verify_tls)
            session.assert_not_called()

    def test_load_config_rejects_conflicting_tls_settings_without_session(self):
        os.environ["UNFBACKUP_ALLOW_INSECURE_TLS"] = "yes"
        with patch.object(requests, "Session") as session:
            for variable in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
                with self.subTest(variable=variable), patch.dict(os.environ, {variable: "/custom-ca.pem"}):
                    with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_ALLOW_INSECURE_TLS conflicts"):
                        unfbackup.load_config()
            session.assert_not_called()

    def test_load_config_preserves_validation_order(self):
        os.environ.update(
            UNFBACKUP_USERNAME="",
            UNFBACKUP_DEST_DIR=str(self.dest_dir / "missing"),
            UNFBACKUP_ALLOW_INSECURE_TLS="yes",
            REQUESTS_CA_BUNDLE="/custom-ca.pem",
        )
        with patch.object(requests, "Session") as session:
            with self.assertRaisesRegex(unfbackup.BackupError, "missing required environment variable: UNFBACKUP_USERNAME"):
                unfbackup.load_config()
            os.environ["UNFBACKUP_USERNAME"] = "user"
            with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_DEST_DIR is not an existing directory"):
                unfbackup.load_config()
            os.environ["UNFBACKUP_DEST_DIR"] = str(self.dest_dir)
            with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_ALLOW_INSECURE_TLS conflicts"):
                unfbackup.load_config()
            session.assert_not_called()

    def test_missing_required_environment_variables(self):
        for name in (
            "UNFBACKUP_USERNAME",
            "UNFBACKUP_PASSWORD",
            "UNFBACKUP_CONTROLLER_URL",
            "UNFBACKUP_DEST_DIR",
        ):
            for value in (None, ""):
                with self.subTest(name=name, value=value), patch.dict(os.environ):
                    if value is None:
                        del os.environ[name]
                    else:
                        os.environ[name] = value
                    with self.assertRaisesRegex(unfbackup.BackupError, f"missing required environment variable: {name}"):
                        unfbackup.load_config()

    def password_file_path(self):
        return Path(self.enterContext(TemporaryDirectory())) / "secret"

    def test_password_file_preserves_password_characters(self):
        os.environ.pop("UNFBACKUP_PASSWORD")
        path = self.password_file_path()
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
        for content, expected in (
            (" secret  ", " secret  "),
            (" secret  \n", " secret  "),
            (" secret  \r\n", " secret  "),
            ("sécret\n\n", "sécret\n"),
            (" ", " "),
            ("secret\r", "secret\r"),
        ):
            with self.subTest(content=content):
                path.write_bytes(content.encode("utf-8"))
                self.assertEqual(unfbackup.read_password(), expected)

    def test_password_file_is_used_for_login(self):
        os.environ.pop("UNFBACKUP_PASSWORD")
        path = self.password_file_path()
        path.write_bytes(b" secret  \r\n")
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
        result = self.run_requests(
            [
                response(headers={"X-CSRF-Token": "token"}),
                response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                response(),
            ],
            ["login", "download", "logout"], expected_password=" secret  ",
        )
        self.assertEqual(result, (0, f"{self.output}\n", ""))
        self.assert_backup(b"new backup")

    def test_password_file_conflicts_with_password_variable(self):
        path = self.password_file_path()
        path.write_text("file-secret", encoding="utf-8")
        os.environ["UNFBACKUP_PASSWORD"] = "password"
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
        with self.assertRaisesRegex(
            unfbackup.BackupError, "set only one of UNFBACKUP_PASSWORD and UNFBACKUP_PASSWORD_FILE",
        ) as error:
            unfbackup.read_password()
        self.assertNotIn("file-secret", str(error.exception))

    def test_password_file_is_not_logged_on_login_failure(self):
        os.environ.pop("UNFBACKUP_PASSWORD")
        path = self.password_file_path()
        path.write_text("file-secret\n", encoding="utf-8")
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
        result = self.run_requests(
            [response(status=401)], ["login"], expected_password="file-secret",
        )
        stderr = self.assert_failed_before_save(result, "401")
        self.assertNotIn("file-secret", stderr)

    def test_invalid_password_files(self):
        os.environ["UNFBACKUP_PASSWORD"] = ""
        path = self.password_file_path()
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
        for content, error in (
            (None, "check the path and permissions"),
            (b"", "is empty"),
            (b"\n", "is empty"),
            (b"\r\n", "is empty"),
            (b"file-secret\xff", "must contain UTF-8 text"),
        ):
            with self.subTest(content=content):
                if content is not None:
                    path.write_bytes(content)
                with self.assertRaisesRegex(unfbackup.BackupError, error) as raised:
                    unfbackup.read_password()
                self.assertIn("UNFBACKUP_PASSWORD_FILE", str(raised.exception))
                self.assertNotIn("file-secret", str(raised.exception))
                result = self.run_requests([], [])
                stderr = self.assert_failed_before_save(result, error)
                self.assertNotIn(str(path), stderr)
                self.assertNotIn("file-secret", stderr)
        os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path.parent)
        with self.assertRaisesRegex(unfbackup.BackupError, "check the path and permissions"):
            unfbackup.read_password()
        with patch.object(Path, "read_bytes", side_effect=PermissionError("file-secret")):
            with self.assertRaisesRegex(unfbackup.BackupError, "check the path and permissions") as raised:
                unfbackup.read_password()
        self.assertNotIn("file-secret", str(raised.exception))
        result = self.run_requests([], [])
        stderr = self.assert_failed_before_save(result, "check the path and permissions")
        self.assertNotIn(str(path.parent), stderr)

    def test_destination_must_be_an_existing_directory(self):
        for path in (self.dest_dir / "missing", self.output):
            with self.subTest(path=path):
                os.environ["UNFBACKUP_DEST_DIR"] = str(path)
                with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_DEST_DIR is not an existing directory"):
                    unfbackup.load_config()

    def test_configured_filename_must_not_be_a_path(self):
        for filename in ("/absolute.unf", "../outside.unf", "sub/file.unf", "sub\\file.unf"):
            with self.subTest(filename=filename):
                with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_DEST_FILENAME must be a file name"):
                    unfbackup.dest_filename(filename)

    def test_unusable_filenames(self):
        for filename in (".", "..", " ", " \t", "\u00a0", "bad\x00name.unf", "bad\nname.unf",
                         "bad\rname.unf", "bad\tname.unf", "bad\x1bname.unf", "bad\x7fname.unf",
                         "bad\x85name.unf", "bad\u2028name.unf", "bad\u2029name.unf"):
            with self.subTest(filename=filename):
                self.assertFalse(unfbackup.usable_filename(filename))
                with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_DEST_FILENAME must be a file name") as raised:
                    unfbackup.dest_filename(filename)
                message = str(raised.exception)
                self.assertEqual(len(message.splitlines()), 1)
                self.assertNotIn("bad", message)
        self.assertFalse(unfbackup.usable_filename(""))
        self.assertIsNone(unfbackup.dest_filename(""))

    def test_valid_configured_filename_preserves_spaces(self):
        filename = "fixed backup.unf"
        self.assertTrue(unfbackup.usable_filename(filename))
        self.assertEqual(unfbackup.dest_filename(filename), filename)

    def test_missing_csrf_token_stops_before_download(self):
        for headers in ({}, {"X-CSRF-Token": ""}):
            with self.subTest(headers=headers):
                result = self.run_requests([response(headers=headers)], ["login"])
                self.assert_failed_before_save(result, "login response did not include X-CSRF-Token")

    def test_login_response_close_error_stops_before_download_and_logout(self):
        close = requests.Response.close

        def close_response(response):
            close(response)
            if response.url.endswith("/api/auth/login"):
                raise requests.ConnectionError("login response close failed")

        with patch.object(requests.Response, "close", autospec=True, side_effect=close_response):
            status, stdout, stderr = self.run_requests(
                [response(headers={"X-CSRF-Token": "token"})],
                ["login"],
            )
        self.assertEqual((status, stdout, stderr), (
            1, "",
            "unfbackup: POST https://controller.example.com/api/auth/login failed: login response close failed\n",
        ))
        self.assert_backup(b"previous backup")

    def test_login_errors_stop_before_download(self):
        for failure, message in (
            (requests.exceptions.SSLError("certificate verify failed"),
             "api/auth/login failed: certificate verify failed"),
            (requests.exceptions.ConnectTimeout("connection timed out"),
             "api/auth/login failed: connection timed out"),
            (requests.exceptions.ReadTimeout("read timed out"),
             "api/auth/login failed: read timed out"),
            (expired_response(), f"backup exceeded its {unfbackup.BACKUP_TIMEOUT}-second time limit"),
        ):
            with self.subTest(message=message):
                result = self.run_requests([failure], ["login"])
                self.assert_failed_before_save(result, message)

    def test_tls_verification_with_local_certificate(self):
        with local_https_server() as (controller, ca):
            os.environ["UNFBACKUP_CONTROLLER_URL"] = controller
            for settings, expected_error, expected_warning in (
                ({}, "certificate verify failed", ""),
                ({"REQUESTS_CA_BUNDLE": str(ca)}, None, ""),
                ({"CURL_CA_BUNDLE": str(ca)}, None, ""),
                ({"REQUESTS_CA_BUNDLE": str(ca.with_name("missing.pem"))}, "CA certificate bundle", ""),
                ({"UNFBACKUP_ALLOW_INSECURE_TLS": "1"}, None,
                 "unfbackup: warning: TLS certificate verification is disabled\n"),
            ):
                with self.subTest(settings=settings), patch.dict(os.environ, settings):
                    self.output.write_bytes(b"previous backup")
                    result = self.run_main()
                    if expected_error:
                        self.assert_failed_before_save(result, expected_error)
                    else:
                        self.assertEqual(result, (0, f"{self.output}\n", expected_warning))
                        self.assert_backup(b"new backup")

    def test_download_read_timeout_preserves_previous_backup(self):
        error = requests.exceptions.ReadTimeout("read timed out")
        result = self.run_requests(
            [response(headers={"X-CSRF-Token": "token"}), error, response()],
            ["login", "download", "logout"],
        )
        stderr = self.assert_failed_before_save(result, "api/backup/download failed")
        self.assertIn(str(error), stderr)

    def test_invalid_controller_urls(self):
        for value in (
            "https://:443",
            "https://example.com:abc",
            "https://example.com:65536",
            "https://example.com:0",
            "https://example.com:",
            "https://[bad",
            "https://[::1]junk",
            "https://example..com",
            "https://example%40com",
            "https://example.com\\other.example.com",
            "https://example.com\n",
            "https://url-user:url-secret@example.com",
            "https://@example.com",
            "https://example.com?token=url-secret",
            "https://example.com#url-secret",
            "https://example.com?",
            "https://example.com#",
            "http://example.com",
        ):
            with self.subTest(value=value):
                with self.assertRaisesRegex(unfbackup.BackupError, "UNFBACKUP_CONTROLLER_URL must") as raised:
                    unfbackup.base_url(value)
                message = str(raised.exception)
                self.assertNotIn(value, message)
                self.assertNotIn("url-user", message)
                self.assertNotIn("url-secret", message)

    def test_invalid_controller_url_stops_before_login(self):
        os.environ["UNFBACKUP_CONTROLLER_URL"] = "https://url-user:url-secret@example.com"
        result = self.run_requests([], [])
        stderr = self.assert_failed_before_save(result, "UNFBACKUP_CONTROLLER_URL must not contain credentials")
        self.assertNotIn("url-user", stderr)
        self.assertNotIn("url-secret", stderr)

    def test_base_url_preserves_original_address(self):
        for controller in (
            "https://controller.example.com",
            "https://controller.example.com:8443",
            "https://[2001:db8::1]:8443",
            "https://controller.example.com/unifi",
            "https://controller.example.com:8443/proxy/unifi",
            "https://bücher.example",
            "https://controller.example.com.",
            "https://controller.example.com/proxy@name",
        ):
            for suffix in ("", "/", "///"):
                with self.subTest(controller=controller, suffix=suffix):
                    self.assertEqual(unfbackup.base_url(controller + suffix), controller + "/")

    def test_controller_url_keeps_port_and_proxy_path(self):
        controller = "https://[2001:db8::1]:8443/proxy/unifi"
        os.environ["UNFBACKUP_CONTROLLER_URL"] = controller
        result = self.run_requests(
            [
                response(headers={"X-CSRF-Token": "token"}),
                response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                response(),
            ],
            ["login", "download", "logout"], controller=controller,
        )
        self.assertEqual(result, (0, f"{self.output}\n", ""))
        self.assert_backup(b"new backup")

    def test_saves_and_replaces_backup(self):
        body = b"new backup" * unfbackup.CHUNK_SIZE
        self.assertEqual(self.run_backup(body), (0, f"{self.output}\n", ""))
        self.assert_backup(body)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_automatic_names_preserve_previous_backups(self):
        del os.environ["UNFBACKUP_DEST_FILENAME"]
        first = self.dest_dir / "2026.12.18-123456-controller.unf"
        second = self.dest_dir / "2026.12.18-123456-controller-1.unf"
        third = self.dest_dir / "2026.12.18-123456-controller-2.unf"
        with patch("unfbackup.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 18, 12, 34, 56)
            for path, body in ((first, b"first"), (second, b"second"), (third, b"third")):
                self.assertEqual(self.run_backup(body), (0, f"{path}\n", ""))
        self.assertEqual(set(self.dest_dir.iterdir()), {self.output, first, second, third})
        for path, body in ((first, b"first"), (second, b"second"), (third, b"third")):
            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_concurrent_automatic_names_preserve_both_backups(self):
        barrier = Barrier(2, timeout=5)
        destination = self.dest_dir / "2026.12.18-123456-controller.unf"
        bodies = (b"first" * unfbackup.CHUNK_SIZE, b"second" * unfbackup.CHUNK_SIZE)

        def publish(source):
            barrier.wait()
            return unfbackup.publish_backup(source, destination, replace_existing=False)

        with TemporaryDirectory(dir=self.dest_dir) as directory:
            sources = (Path(directory) / "first", Path(directory) / "second")
            for source, body in zip(sources, bodies):
                source.write_bytes(body)
                source.chmod(0o600)
            with ThreadPoolExecutor(max_workers=2) as executor:
                paths = list(executor.map(publish, sources))

        self.assertEqual(set(paths), {
            self.dest_dir / "2026.12.18-123456-controller.unf",
            self.dest_dir / "2026.12.18-123456-controller-1.unf",
        })
        self.assertEqual(set(self.dest_dir.iterdir()), {self.output, *paths})
        for path, body in zip(paths, bodies):
            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(self.output.read_bytes(), b"previous backup")

    def test_automatic_publication_error_cleans_up_temporary_file(self):
        del os.environ["UNFBACKUP_DEST_FILENAME"]
        with patch("unfbackup.datetime") as clock, patch(
            "unfbackup.os.link", side_effect=OSError(errno.EIO, "I/O error"),
        ):
            clock.now.return_value = datetime(2026, 12, 18, 12, 34, 56)
            result = self.run_backup(b"new backup")
        stderr = self.assert_failed_before_save(result, str(self.dest_dir / "2026.12.18-123456-controller.unf"))
        self.assertIn("I/O error", stderr)

    def test_empty_download_preserves_previous_backup(self):
        for encoding, body in (("identity", b""), ("gzip", gzip.compress(b""))):
            with self.subTest(encoding=encoding):
                result = self.run_backup(body, headers={
                    "Filename": "controller.unf", "Content-Encoding": encoding,
                })
                self.assert_failed_before_save(result, "did not include backup data")

    def test_truncated_download_preserves_previous_backup(self):
        body = b"x" * (unfbackup.CHUNK_SIZE + 1)
        result = self.run_backup(body, content_length=len(body) + 1)
        self.assert_failed_before_save(result, "api/backup/download failed")

    def test_invalid_download_headers_preserve_previous_backup(self):
        for status_code, headers, message in (
            (206, {"Content-Range": "bytes 0-3/500", "Content-Length": "4"}, "unexpected HTTP status 206"),
            (200, {"Content-Range": "bytes 0-3/500"}, "Content-Range"),
            (200, {"Content-Type": "Text/HTML; charset=UTF-8"}, "Content-Type"),
            (200, {"Content-Type": "application/xhtml+xml"}, "Content-Type"),
            (200, {"Content-Type": "application/json; charset=utf-8"}, "Content-Type"),
            (200, {"Content-Type": "application/problem+json"}, "Content-Type"),
            (200, {"Content-Encoding": "br"}, "unsupported download Content-Encoding"),
        ):
            with self.subTest(status=status_code, headers=headers):
                result = self.run_backup(
                    b"data", download_status=status_code, headers={"Filename": "controller.unf", **headers},
                )
                self.assert_failed_before_save(result, message)

    def test_missing_or_blank_filename_preserves_previous_backup(self):
        for configured in (self.output.name, ""):
            os.environ["UNFBACKUP_DEST_FILENAME"] = configured
            for headers in (
                {"Content-Type": "text/plain"},
                {"Content-Type": "application/octet-stream"},
                {"Filename": "", "Content-Type": "application/octet-stream"},
                {"Filename": "   ", "Content-Type": "application/octet-stream"},
            ):
                with self.subTest(configured=configured, headers=headers):
                    result = self.run_backup(b"Backup creation failed", headers=headers)
                    self.assert_failed_before_save(result, "did not include Filename")

    def test_text_download_preserves_previous_backup(self):
        for configured in (self.output.name, ""):
            os.environ["UNFBACKUP_DEST_FILENAME"] = configured
            with self.subTest(configured=configured):
                result = self.run_backup(b"Backup creation failed", headers={
                    "Filename": "controller.unf", "Content-Type": "Text/Plain; charset=UTF-8",
                })
                self.assert_failed_before_save(result, "Content-Type: text/plain")

    def test_unusable_download_basenames(self):
        for filename in ("/", "//", "/sub/ ", "/sub/.", "/sub/..", "/sub/"):
            with self.subTest(filename=filename):
                with self.assertRaisesRegex(unfbackup.BackupError, "download response included an unusable Filename"):
                    unfbackup.automatic_filename(filename)

    def test_unusable_download_filename_preserves_previous_backup(self):
        os.environ["UNFBACKUP_DEST_FILENAME"] = ""
        result = self.run_backup(b"new backup", headers={"Filename": "/sub/"})
        stderr = self.assert_failed_before_save(result, "download response included an unusable Filename")
        self.assertEqual(len(stderr.splitlines()), 1)
        self.assertNotIn("/sub/", stderr)

    def test_fixed_filename_uses_configured_name(self):
        for filename in ("controller.unf", "bad\nname.unf", "/sub/"):
            with self.subTest(filename=filename):
                self.output.write_bytes(b"previous backup")
                self.assertEqual(self.run_backup(b"new backup", headers={"Filename": filename}),
                                 (0, f"{self.output}\n", ""))
                self.assert_backup(b"new backup")
                self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_automatic_filename_preserves_spaces_and_timestamp(self):
        controller_filename = "/backups/controller backup.unf"
        automatic = self.dest_dir / "2026.12.18-123456-controller backup.unf"
        del os.environ["UNFBACKUP_DEST_FILENAME"]
        with patch("unfbackup.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 18, 12, 34, 56)
            result = self.run_backup(b"new backup", headers={"Filename": controller_filename})
        self.assertEqual(result, (0, f"{automatic}\n", ""))
        self.assertEqual(automatic.read_bytes(), b"new backup")
        self.assertEqual(set(self.dest_dir.iterdir()), {self.output, automatic})
        self.assertEqual(self.output.read_bytes(), b"previous backup")

    def test_binary_download_without_content_length(self):
        body = b"\x01"
        automatic = self.dest_dir / "2026.12.18-123456-controller.unf"
        for configured, path in ((self.output.name, self.output), ("", automatic)):
            os.environ["UNFBACKUP_DEST_FILENAME"] = configured
            for content_type in ("application/octet-stream", None):
                with self.subTest(configured=configured, content_type=content_type):
                    headers = {"Filename": "controller.unf"}
                    if content_type is not None:
                        headers["Content-Type"] = content_type
                    self.output.write_bytes(b"previous backup")
                    with patch("unfbackup.datetime") as clock:
                        clock.now.return_value = datetime(2026, 12, 18, 12, 34, 56)
                        self.assertEqual(self.run_backup(body, headers=headers), (0, f"{path}\n", ""))
                    self.assertEqual(path.read_bytes(), body)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                    self.assertEqual(set(self.dest_dir.iterdir()), {self.output, path})
                    if not configured:
                        self.assertEqual(self.output.read_bytes(), b"previous backup")
                        path.unlink()

    def test_gzip_download(self):
        body = b"new backup" * unfbackup.CHUNK_SIZE
        encoded = gzip.compress(body)
        for encoding in ("gzip", "x-gzip"):
            for content_length in (len(encoded), None):
                with self.subTest(encoding=encoding, content_length=content_length):
                    self.assertEqual(self.run_backup(encoded, content_length=content_length, headers={
                        "Filename": "controller.unf", "Content-Encoding": encoding,
                    }), (0, f"{self.output}\n", ""))
                    self.assert_backup(body)

    def test_invalid_gzip_preserves_previous_backup(self):
        encoded = gzip.compress(b"new backup" * unfbackup.CHUNK_SIZE)
        for body in (encoded[:-4], encoded[:-8] + bytes([encoded[-8] ^ 1]) + encoded[-7:]):
            with self.subTest(length=len(body)):
                result = self.run_backup(body, content_length=len(body), headers={
                    "Filename": "controller.unf", "Content-Encoding": "gzip",
                })
                self.assert_failed_before_save(result, "invalid gzip download response")

    def test_gzip_with_truncated_transfer_preserves_previous_backup(self):
        encoded = gzip.compress(b"new backup" * unfbackup.CHUNK_SIZE)
        result = self.run_backup(encoded, content_length=len(encoded) + 1, headers={
            "Filename": "controller.unf", "Content-Encoding": "gzip",
        })
        self.assert_failed_before_save(result, "api/backup/download failed")

    def test_backup_timeout_preserves_previous_backup_and_allows_next_run(self):
        previous_handler = signal.getsignal(signal.SIGALRM)
        with patch("unfbackup.BACKUP_TIMEOUT", 0.15):
            result = self.run_requests(
                [
                    response(headers={"X-CSRF-Token": "token"}),
                    slow_response(headers={"Filename": "controller.unf"}),
                    response(),
                ],
                ["login", "download", "logout"],
            )
        self.assert_failed_before_save(result, "backup exceeded")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
        self.assertEqual(signal.getsignal(signal.SIGALRM), previous_handler)
        self.assertEqual(self.run_backup(b"next backup"), (0, f"{self.output}\n", ""))
        self.assert_backup(b"next backup")

    def test_logout_timeouts_report_saved_backup(self):
        for failure, message in (
            (expired_response(), f"logout exceeded its {unfbackup.LOGOUT_TIMEOUT}-second time limit"),
            (requests.exceptions.ReadTimeout("read timed out"), "api/auth/logout failed: read timed out"),
        ):
            with self.subTest(message=message):
                self.output.write_bytes(b"previous backup")
                status, stdout, stderr = self.run_requests(
                    [
                        response(headers={"X-CSRF-Token": "token"}),
                        response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                        failure,
                    ],
                    ["login", "download", "logout"],
                )
                self.assertEqual((status, stdout), (1, f"{self.output}\n"))
                self.assertIn("but logout failed", stderr)
                self.assertIn(message, stderr)
                self.assert_backup(b"new backup")

    def test_write_error_preserves_previous_backup(self):
        error = OSError(errno.ENOSPC, "No space left on device")
        with patch("unfbackup.os.fsync", side_effect=error):
            result = self.run_backup(b"new backup")
        stderr = self.assert_failed_before_save(result, str(self.output))
        self.assertIn("No space left on device", stderr)

    def test_replace_error_preserves_previous_backup(self):
        with patch("unfbackup.os.replace", side_effect=OSError(errno.EACCES, "Permission denied")):
            result = self.run_backup(b"new backup")
        stderr = self.assert_failed_before_save(result, str(self.output))
        self.assertIn("Permission denied", stderr)
        self.assertNotIn("logout failed", stderr)

    def test_logout_error_reports_saved_backup(self):
        status, stdout, stderr = self.run_backup(b"new backup", logout_status=500)
        self.assertEqual((status, stdout), (1, f"{self.output}\n"))
        self.assertIn(f"backup saved to {self.output}, but logout failed", stderr)
        self.assert_backup(b"new backup")

    def test_logout_error_preserves_download_error(self):
        result = self.run_backup(b"", logout_status=500)
        stderr = self.assert_failed_before_save(result, "did not include backup data")
        self.assertIn(
            "logout failed: POST https://controller.example.com/api/auth/logout failed: unexpected HTTP status 500",
            stderr,
        )

    def test_api_error_statuses_are_rejected(self):
        steps = ["login", "download", "logout"]
        for status_code, step, location in (
            (307, "login", "http://other.example.com/redirected"),
            (308, "login", "https://other.example.com/redirected"),
            (301, "download", "/redirected"),
            (302, "logout", "http://controller.example.com/redirected"),
            (401, "login", None),
            (403, "download", None),
            (401, "logout", None),
            (199, "login", None),
            (300, "login", None),
            (304, "login", None),
            (399, "login", None),
            (600, "login", None),
        ):
            with self.subTest(status=status_code, step=step, location=location):
                self.output.write_bytes(b"previous backup")
                headers = {"X-CSRF-Token": "token", "Filename": "controller.unf"}
                if location is not None:
                    headers["Location"] = location
                responses = [
                    response(headers={"X-CSRF-Token": "token"}),
                    response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                    response(),
                ]
                responses[steps.index(step)] = response(status=status_code, headers=headers, body=b"error response")
                expected_steps = ["login"] if step == "login" else steps
                result = self.run_requests(responses, expected_steps)
                method, endpoint = API_ENDPOINTS[step]
                message = (
                    f"{method} https://controller.example.com/{endpoint} failed: "
                    f"unexpected HTTP status {status_code}"
                )
                if step == "logout":
                    status, stdout, stderr = result
                    self.assertEqual((status, stdout), (1, f"{self.output}\n"))
                    self.assertIn(message, stderr)
                    self.assertIn("but logout failed", stderr)
                    self.assert_backup(b"new backup")
                else:
                    self.assert_failed_before_save(result, message)

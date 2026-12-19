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
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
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


class BackupTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dest_dir = Path(directory.name)
        self.output = self.dest_dir / "backup.unf"
        self.output.write_bytes(b"previous backup")

        environment = patch.dict(os.environ, {
            "UNFBACKUP_USERNAME": "user",
            "UNFBACKUP_PASSWORD": "password",
            "UNFBACKUP_CONTROLLER_URL": "https://controller.example.com",
            "UNFBACKUP_DEST_DIR": str(self.dest_dir),
            "UNFBACKUP_DEST_FILENAME": self.output.name,
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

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

        def send(adapter, request, **kwargs):
            result = next(responses)
            if isinstance(result, requests.RequestException):
                raise result
            return adapter.build_response(request, result)

        stdout, stderr = StringIO(), StringIO()
        with patch.object(requests.adapters.HTTPAdapter, "send", autospec=True, side_effect=send) as adapter_send:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = unfbackup.main()

        endpoints = {
            "login": ("POST", f"{controller}/api/auth/login"),
            "download": ("GET", f"{controller}/api/backup/download"),
            "logout": ("POST", f"{controller}/api/auth/logout"),
        }
        calls = adapter_send.call_args_list
        self.assertEqual(
            [(call.args[1].method, call.args[1].url) for call in calls],
            [endpoints[step] for step in expected_steps],
        )
        for step, call in zip(expected_steps, calls):
            self.assertEqual(call.kwargs["timeout"], (unfbackup.CONNECT_TIMEOUT, unfbackup.READ_TIMEOUT))
            self.assertTrue(call.kwargs["verify"])
            if step == "login":
                self.assertEqual(json.loads(call.args[1].body), {
                    "username": "user", "password": expected_password,
                })
            if step == "download":
                self.assertTrue(call.kwargs["stream"])
                self.assertEqual(call.args[1].headers["Accept-Encoding"], "identity")
            if step == "logout":
                self.assertEqual(call.args[1].headers["X-CSRF-Token"], "token")
        self.assertNotIn("password", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def assert_backup(self, content):
        self.assertEqual(self.output.read_bytes(), content)
        self.assertEqual(list(self.dest_dir.iterdir()), [self.output])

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
        os.environ["REQUESTS_CA_BUNDLE"] = "/custom-ca.pem"
        with patch.object(requests, "Session") as session:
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
                    status, stdout, stderr = self.run_requests([], [])
                    self.assertEqual((status, stdout), (1, ""))
                    self.assertIn(f"missing required environment variable: {name}", stderr)
                    self.assert_backup(b"previous backup")

    def test_password_file_preserves_password_characters(self):
        os.environ.pop("UNFBACKUP_PASSWORD")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret"
            os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
            for content, expected in (
                (" secret  ", " secret  "),
                (" secret  \n", " secret  "),
                (" secret  \r\n", " secret  "),
                ("sécret\n\n", "sécret\n"),
                (" ", " "),
            ):
                with self.subTest(content=content):
                    path.write_bytes(content.encode("utf-8"))
                    status, stdout, stderr = self.run_requests(
                        [
                            response(headers={"X-CSRF-Token": "token"}),
                            response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                            response(),
                        ],
                        ["login", "download", "logout"], expected_password=expected,
                    )
                    self.assertEqual((status, stdout, stderr), (0, f"{self.output}\n", ""))
                    self.assert_backup(b"new backup")

    def test_password_file_conflicts_with_password_variable(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret"
            path.write_text("file-secret", encoding="utf-8")
            os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
            status, stdout, stderr = self.run_requests([], [])
            self.assertEqual((status, stdout), (1, ""))
            self.assertIn("set only one of UNFBACKUP_PASSWORD and UNFBACKUP_PASSWORD_FILE", stderr)
            self.assertNotIn("file-secret", stderr)
            self.assert_backup(b"previous backup")

    def test_password_file_is_not_logged_on_login_failure(self):
        os.environ.pop("UNFBACKUP_PASSWORD")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret"
            path.write_text("file-secret\n", encoding="utf-8")
            os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
            status, stdout, stderr = self.run_requests(
                [response(status=401)], ["login"], expected_password="file-secret",
            )
            self.assertEqual((status, stdout), (1, ""))
            self.assertIn("401", stderr)
            self.assertNotIn("file-secret", stderr)
            self.assert_backup(b"previous backup")

    def test_invalid_password_files_stop_before_login(self):
        os.environ["UNFBACKUP_PASSWORD"] = ""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret"
            os.environ["UNFBACKUP_PASSWORD_FILE"] = str(path)
            for content, error in (
                (None, "cannot read"),
                (b"", "is empty"),
                (b"\n", "is empty"),
                (b"\r\n", "is empty"),
                (b"file-secret\xff", "cannot read"),
            ):
                with self.subTest(content=content):
                    if content is not None:
                        path.write_bytes(content)
                    status, stdout, stderr = self.run_requests([], [])
                    self.assertEqual((status, stdout), (1, ""))
                    self.assertIn("UNFBACKUP_PASSWORD_FILE", stderr)
                    self.assertIn(error, stderr)
                    self.assertNotIn("file-secret", stderr)
                    self.assert_backup(b"previous backup")
            with patch.object(Path, "read_bytes", side_effect=PermissionError("file-secret")):
                status, stdout, stderr = self.run_requests([], [])
            self.assertEqual((status, stdout), (1, ""))
            self.assertIn("cannot read UNFBACKUP_PASSWORD_FILE", stderr)
            self.assertNotIn("file-secret", stderr)
            self.assert_backup(b"previous backup")

    def test_destination_must_be_an_existing_directory(self):
        for path in (self.dest_dir / "missing", self.output):
            with self.subTest(path=path):
                os.environ["UNFBACKUP_DEST_DIR"] = str(path)
                status, stdout, stderr = self.run_requests([], [])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("UNFBACKUP_DEST_DIR is not an existing directory", stderr)
                self.assert_backup(b"previous backup")

    def test_configured_filename_must_not_be_a_path(self):
        for filename in (".", "..", "/absolute.unf", "../outside.unf", "sub/file.unf", "sub\\file.unf"):
            with self.subTest(filename=filename):
                os.environ["UNFBACKUP_DEST_FILENAME"] = filename
                status, stdout, stderr = self.run_requests([], [])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("UNFBACKUP_DEST_FILENAME must be a file name", stderr)
                self.assert_backup(b"previous backup")

    def test_unusable_configured_filenames_stop_before_login(self):
        for filename in (" ", " \t", "\u00a0", "bad\nname.unf", "bad\rname.unf",
                         "bad\tname.unf", "bad\x1bname.unf", "bad\x7fname.unf",
                         "bad\x85name.unf", "bad\u2028name.unf", "bad\u2029name.unf"):
            with self.subTest(filename=filename):
                os.environ["UNFBACKUP_DEST_FILENAME"] = filename
                status, stdout, stderr = self.run_requests([], [])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("UNFBACKUP_DEST_FILENAME must be a file name", stderr)
                self.assertEqual(len(stderr.splitlines()), 1)
                self.assertNotIn("bad", stderr)
                self.assert_backup(b"previous backup")

    def test_missing_csrf_token_stops_before_download(self):
        for headers in ({}, {"X-CSRF-Token": ""}):
            with self.subTest(headers=headers):
                status, stdout, stderr = self.run_requests([response(headers=headers)], ["login"])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("login response did not include X-CSRF-Token", stderr)
                self.assert_backup(b"previous backup")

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

    def test_unauthorized_requests(self):
        for status_code in (401, 403):
            for step, method, endpoint in (
                ("login", "POST", "auth/login"),
                ("download", "GET", "backup/download"),
                ("logout", "POST", "auth/logout"),
            ):
                with self.subTest(status=status_code, step=step):
                    self.output.write_bytes(b"previous backup")
                    if step == "login":
                        result = self.run_requests([response(status=status_code)], ["login"])
                    elif step == "download":
                        result = self.run_backup(b"new backup", download_status=status_code)
                    else:
                        result = self.run_backup(b"new backup", logout_status=status_code)
                    status, stdout, stderr = result
                    self.assertEqual(status, 1)
                    self.assertIn(
                        f"{method} https://controller.example.com/api/{endpoint} failed: "
                        f"unexpected HTTP status {status_code}", stderr,
                    )
                    if step == "logout":
                        self.assertEqual(stdout, f"{self.output}\n")
                        self.assertIn("but logout failed", stderr)
                        self.assert_backup(b"new backup")
                    else:
                        self.assertEqual(stdout, "")
                        self.assert_backup(b"previous backup")

    def test_login_transport_errors_stop_before_download(self):
        for error in (
            requests.exceptions.SSLError("certificate verify failed"),
            requests.exceptions.ConnectTimeout("connection timed out"),
        ):
            with self.subTest(error=error):
                status, stdout, stderr = self.run_requests([error], ["login"])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("api/auth/login failed", stderr)
                self.assertIn(str(error), stderr)
                self.assert_backup(b"previous backup")

    def test_conflicting_tls_settings_stop_before_login(self):
        os.environ["UNFBACKUP_ALLOW_INSECURE_TLS"] = "yes"
        for variable in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
            with self.subTest(variable=variable), patch.dict(os.environ, {variable: "/custom-ca.pem"}):
                status, stdout, stderr = self.run_requests([], [])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("UNFBACKUP_ALLOW_INSECURE_TLS conflicts", stderr)
                self.assert_backup(b"previous backup")

    def test_tls_verification_with_local_certificate(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.send_response(200)
                self.send_header("X-CSRF-Token", "token")
                self.end_headers()

            def do_GET(self):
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
                os.environ["UNFBACKUP_CONTROLLER_URL"] = f"https://127.0.0.1:{server.server_port}"
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    for settings, expected_error in (
                        ({}, "certificate verify failed"),
                        ({"REQUESTS_CA_BUNDLE": str(ca)}, None),
                        ({"CURL_CA_BUNDLE": str(ca)}, None),
                        ({"REQUESTS_CA_BUNDLE": str(ca.with_name("missing.pem"))}, "CA certificate bundle"),
                        ({"UNFBACKUP_ALLOW_INSECURE_TLS": "1"}, None),
                    ):
                        with self.subTest(settings=settings), patch.dict(os.environ, settings):
                            self.output.write_bytes(b"previous backup")
                            stdout, stderr = StringIO(), StringIO()
                            with redirect_stdout(stdout), redirect_stderr(stderr):
                                status = unfbackup.main()
                            if expected_error is not None:
                                self.assertEqual((status, stdout.getvalue()), (1, ""))
                                self.assertIn(expected_error, stderr.getvalue())
                                self.assertNotIn("Traceback", stderr.getvalue())
                                self.assert_backup(b"previous backup")
                            else:
                                self.assertEqual((status, stdout.getvalue()), (0, f"{self.output}\n"))
                                self.assert_backup(b"new backup")
                                expected_warning = ""
                                if "UNFBACKUP_ALLOW_INSECURE_TLS" in settings:
                                    expected_warning = "unfbackup: warning: TLS certificate verification is disabled\n"
                                self.assertEqual(stderr.getvalue(), expected_warning)
                finally:
                    server.shutdown()
                    thread.join()

    def test_download_read_timeout_preserves_previous_backup(self):
        error = requests.exceptions.ReadTimeout("read timed out")
        status, stdout, stderr = self.run_requests(
            [response(headers={"X-CSRF-Token": "token"}), error, response()],
            ["login", "download", "logout"],
        )
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("api/backup/download failed", stderr)
        self.assertIn(str(error), stderr)
        self.assert_backup(b"previous backup")

    def test_invalid_controller_urls_are_rejected_before_login(self):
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
                os.environ["UNFBACKUP_CONTROLLER_URL"] = value
                status, stdout, stderr = self.run_requests([], [])
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("UNFBACKUP_CONTROLLER_URL must", stderr)
                self.assertNotIn("Traceback", stderr)
                self.assertNotIn(value, stderr)
                self.assertNotIn("url-user", stderr)
                self.assertNotIn("url-secret", stderr)
                self.assert_backup(b"previous backup")

    def test_valid_controller_urls_keep_port_and_path_prefix(self):
        for controller in (
            "https://controller.example.com",
            "https://controller.example.com:8443",
            "https://[2001:db8::1]:8443",
            "https://controller.example.com/unifi",
            "https://controller.example.com:8443/proxy/unifi",
        ):
            for suffix in ("", "/"):
                with self.subTest(controller=controller, suffix=suffix):
                    os.environ["UNFBACKUP_CONTROLLER_URL"] = controller + suffix
                    result = self.run_requests(
                        [
                            response(headers={"X-CSRF-Token": "token"}),
                            response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                            response(),
                        ],
                        ["login", "download", "logout"],
                        controller=controller,
                    )
                    self.assertEqual(result, (0, f"{self.output}\n", ""))
                    self.assert_backup(b"new backup")

    def test_base_url_preserves_original_address(self):
        for controller in (
            "https://bücher.example",
            "https://controller.example.com.",
            "https://controller.example.com/proxy@name",
        ):
            with self.subTest(controller=controller):
                self.assertEqual(unfbackup.base_url(controller + "///"), controller + "/")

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
        with patch("unfbackup.os.link", side_effect=OSError(errno.EIO, "I/O error")):
            status, stdout, stderr = self.run_backup(b"new backup")
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("I/O error", stderr)
        self.assert_backup(b"previous backup")

    def test_empty_download_preserves_previous_backup(self):
        for encoding, body in (("identity", b""), ("gzip", gzip.compress(b""))):
            with self.subTest(encoding=encoding):
                status, stdout, stderr = self.run_backup(body, headers={"Content-Encoding": encoding})
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("did not include backup data", stderr)
                self.assert_backup(b"previous backup")

    def test_truncated_download_preserves_previous_backup(self):
        body = b"x" * (unfbackup.CHUNK_SIZE + 1)
        status, stdout, stderr = self.run_backup(body, content_length=len(body) + 1)
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("api/backup/download failed", stderr)
        self.assert_backup(b"previous backup")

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
                status, stdout, stderr = self.run_backup(
                    b"data", download_status=status_code, headers={"Filename": "controller.unf", **headers},
                )
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn(message, stderr)
                self.assert_backup(b"previous backup")

    def test_missing_filename_preserves_previous_backup(self):
        del os.environ["UNFBACKUP_DEST_FILENAME"]
        status, stdout, stderr = self.run_backup(b"new backup", headers={})
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("did not include Filename", stderr)
        self.assert_backup(b"previous backup")

    def test_unusable_download_filenames_preserve_previous_backup(self):
        os.environ["UNFBACKUP_DEST_FILENAME"] = ""
        for filename in ("", "/", "//", ".", "..", " ", "\u00a0", "/sub/ ", "/sub/.",
                         "/sub/..", "/sub/", "bad\x00name.unf", "bad\nname.unf",
                         "bad\rname.unf", "bad\tname.unf", "bad\x1bname.unf",
                         "bad\x7fname.unf", "bad\x85name.unf", "bad\u2028name.unf",
                         "bad\u2029name.unf"):
            with self.subTest(filename=filename):
                status, stdout, stderr = self.run_backup(b"new backup", headers={"Filename": filename})
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("Filename", stderr)
                self.assertEqual(len(stderr.splitlines()), 1)
                self.assertNotIn("bad", stderr)
                self.assert_backup(b"previous backup")

    def test_fixed_filename_ignores_controller_filename(self):
        for headers in ({}, {"Filename": ""}, {"Filename": "/"}, {"Filename": ".."},
                        {"Filename": " "}, {"Filename": "bad\x00name.unf"},
                        {"Filename": "bad\nname.unf"}, {"Filename": "/other/backup.unf"}):
            with self.subTest(headers=headers):
                self.output.write_bytes(b"previous backup")
                self.assertEqual(self.run_backup(b"new backup", headers=headers), (0, f"{self.output}\n", ""))
                self.assert_backup(b"new backup")

    def test_valid_filenames_preserve_spaces_and_timestamp(self):
        controller_filename = "/backups/controller backup.unf"
        configured = self.dest_dir / "fixed backup.unf"
        automatic = self.dest_dir / "2026.12.18-123456-controller backup.unf"
        with patch("unfbackup.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 18, 12, 34, 56)
            for filename, path in ((configured.name, configured), ("", automatic)):
                with self.subTest(filename=filename):
                    os.environ["UNFBACKUP_DEST_FILENAME"] = filename
                    result = self.run_backup(b"new backup", headers={"Filename": controller_filename})
                    self.assertEqual(result, (0, f"{path}\n", ""))
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.read_bytes(), b"new backup")
        self.assertEqual(set(self.dest_dir.iterdir()), {self.output, configured, automatic})
        self.assertEqual(self.output.read_bytes(), b"previous backup")

    def test_binary_download_without_content_length(self):
        body = b"\x01"
        self.assertEqual(self.run_backup(body, headers={
            "Filename": "controller.unf", "Content-Type": "application/octet-stream",
        }), (0, f"{self.output}\n", ""))
        self.assert_backup(body)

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
                status, stdout, stderr = self.run_backup(body, content_length=len(body), headers={
                    "Filename": "controller.unf", "Content-Encoding": "gzip",
                })
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("invalid gzip download response", stderr)
                self.assert_backup(b"previous backup")

    def test_gzip_with_truncated_transfer_preserves_previous_backup(self):
        encoded = gzip.compress(b"new backup" * unfbackup.CHUNK_SIZE)
        status, stdout, stderr = self.run_backup(encoded, content_length=len(encoded) + 1, headers={
            "Filename": "controller.unf", "Content-Encoding": "gzip",
        })
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("api/backup/download failed", stderr)
        self.assert_backup(b"previous backup")

    def test_backup_timeout_preserves_previous_backup_and_allows_next_run(self):
        previous_handler = signal.getsignal(signal.SIGALRM)
        with patch("unfbackup.BACKUP_TIMEOUT", 0.15):
            status, stdout, stderr = self.run_requests(
                [
                    response(headers={"X-CSRF-Token": "token"}),
                    slow_response(headers={"Filename": "controller.unf"}),
                    response(),
                ],
                ["login", "download", "logout"],
            )
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("backup exceeded", stderr)
        self.assert_backup(b"previous backup")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
        self.assertEqual(signal.getsignal(signal.SIGALRM), previous_handler)
        self.assertEqual(self.run_backup(b"next backup"), (0, f"{self.output}\n", ""))
        self.assert_backup(b"next backup")

    def test_login_timeout_stops_before_download(self):
        with patch("unfbackup.BACKUP_TIMEOUT", 0.15):
            status, stdout, stderr = self.run_requests(
                [slow_response(headers={"X-CSRF-Token": "token"})], ["login"],
            )
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("backup exceeded", stderr)
        self.assert_backup(b"previous backup")

    def test_logout_timeout_reports_saved_backup(self):
        with patch("unfbackup.LOGOUT_TIMEOUT", 0.15):
            status, stdout, stderr = self.run_requests(
                [
                    response(headers={"X-CSRF-Token": "token"}),
                    response(headers={"Filename": "controller.unf"}, body=b"new backup"),
                    slow_response(),
                ],
                ["login", "download", "logout"],
            )
        self.assertEqual((status, stdout), (1, f"{self.output}\n"))
        self.assertIn("but logout failed: logout exceeded", stderr)
        self.assert_backup(b"new backup")

    def test_write_error_preserves_previous_backup(self):
        error = OSError(errno.ENOSPC, "No space left on device")
        with patch("unfbackup.os.fsync", side_effect=error):
            status, stdout, stderr = self.run_backup(b"new backup")
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("No space left on device", stderr)
        self.assert_backup(b"previous backup")

    def test_replace_error_preserves_previous_backup(self):
        for logout_status in (200, 500):
            with self.subTest(logout_status=logout_status):
                with patch("unfbackup.os.replace", side_effect=OSError(errno.EACCES, "Permission denied")):
                    status, stdout, stderr = self.run_backup(b"new backup", logout_status=logout_status)
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("Permission denied", stderr)
                if logout_status == 500:
                    self.assertIn("logout failed", stderr)
                    self.assertIn("500", stderr)
                else:
                    self.assertNotIn("logout failed", stderr)
                self.assert_backup(b"previous backup")

    def test_logout_error_reports_saved_backup(self):
        status, stdout, stderr = self.run_backup(b"new backup", logout_status=500)
        self.assertEqual((status, stdout), (1, f"{self.output}\n"))
        self.assertIn(f"backup saved to {self.output}, but logout failed", stderr)
        self.assert_backup(b"new backup")

    def test_logout_error_preserves_download_error(self):
        status, stdout, stderr = self.run_backup(b"", logout_status=500)
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("did not include backup data", stderr)
        self.assertIn("logout failed", stderr)
        self.assert_backup(b"previous backup")

    def test_api_redirects_are_rejected(self):
        for status_code in (301, 302, 307, 308):
            for location in (
                "/redirected",
                "https://other.example.com/redirected",
                "http://controller.example.com/redirected",
                "http://other.example.com/redirected",
            ):
                for step in ("login", "download", "logout"):
                    with self.subTest(status=status_code, location=location, step=step):
                        self.output.write_bytes(b"previous backup")
                        redirect = response(
                            status=status_code,
                            headers={"Location": location, "X-CSRF-Token": "token", "Filename": "controller.unf"},
                            body=b"redirect response",
                        )
                        login = response(headers={"X-CSRF-Token": "token"})
                        backup = response(headers={"Filename": "controller.unf"}, body=b"new backup")
                        logout = response()
                        if step == "login":
                            responses = [redirect]
                            expected_steps = ["login"]
                        else:
                            responses = [login, backup, logout]
                            responses[1 if step == "download" else 2] = redirect
                            expected_steps = ["login", "download", "logout"]

                        status, stdout, stderr = self.run_requests(responses, expected_steps)
                        self.assertEqual(status, 1)
                        self.assertIn(f"unexpected HTTP status {status_code}", stderr)
                        if step == "logout":
                            self.assertEqual(stdout, f"{self.output}\n")
                            self.assertIn("but logout failed", stderr)
                            self.assert_backup(b"new backup")
                        else:
                            self.assertEqual(stdout, "")
                            self.assert_backup(b"previous backup")

    def test_non_success_status_without_location_is_rejected(self):
        for status_code in (199, 300, 304, 399, 600):
            with self.subTest(status=status_code):
                status, stdout, stderr = self.run_requests(
                    [response(status=status_code, headers={"X-CSRF-Token": "token"})],
                    ["login"],
                )
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn(f"unexpected HTTP status {status_code}", stderr)
                self.assert_backup(b"previous backup")

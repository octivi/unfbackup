# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT
#
# Part of the unfbackup UniFi OS controller backup project (https://github.com/octivi/unfbackup)
# Maintained by Octivi's DevOps team (https://octivi.com/devops)

import errno
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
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

    def run_backup(self, body, *, content_length=None, logout_status=200):
        headers = {"Filename": "controller.unf"}
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        return self.run_requests(
            [
                response(headers={"X-CSRF-Token": "token"}),
                response(headers=headers, body=body),
                response(status=logout_status),
            ],
            ["login", "download", "logout"],
        )

    def run_requests(self, responses, expected_steps):
        responses = iter(responses)

        def send(adapter, request, **kwargs):
            return adapter.build_response(request, next(responses))

        stdout, stderr = StringIO(), StringIO()
        with patch.object(requests.adapters.HTTPAdapter, "send", autospec=True, side_effect=send) as adapter_send:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = unfbackup.main()

        endpoints = {
            "login": ("POST", "https://controller.example.com/api/auth/login"),
            "download": ("GET", "https://controller.example.com/api/backup/download"),
            "logout": ("POST", "https://controller.example.com/api/auth/logout"),
        }
        calls = adapter_send.call_args_list
        self.assertEqual(
            [(call.args[1].method, call.args[1].url) for call in calls],
            [endpoints[step] for step in expected_steps],
        )
        for step, call in zip(expected_steps, calls):
            if step == "download":
                self.assertTrue(call.kwargs["stream"])
            if step == "logout":
                self.assertEqual(call.args[1].headers["X-CSRF-Token"], "token")
        self.assertNotIn(os.environ["UNFBACKUP_PASSWORD"], stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def assert_backup(self, content):
        self.assertEqual(self.output.read_bytes(), content)
        self.assertEqual(list(self.dest_dir.iterdir()), [self.output])

    def test_saves_and_replaces_backup(self):
        body = b"new backup" * unfbackup.CHUNK_SIZE
        self.assertEqual(self.run_backup(body), (0, f"{self.output}\n", ""))
        self.assert_backup(body)

    def test_empty_download_preserves_previous_backup(self):
        status, stdout, stderr = self.run_backup(b"")
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("did not include backup data", stderr)
        self.assert_backup(b"previous backup")

    def test_truncated_download_preserves_previous_backup(self):
        body = b"x" * (unfbackup.CHUNK_SIZE + 1)
        status, stdout, stderr = self.run_backup(body, content_length=len(body) + 1)
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("api/backup/download failed", stderr)
        self.assert_backup(b"previous backup")

    def test_write_error_preserves_previous_backup(self):
        error = OSError(errno.ENOSPC, "No space left on device")
        with patch("unfbackup.os.fsync", side_effect=error):
            status, stdout, stderr = self.run_backup(b"new backup")
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("No space left on device", stderr)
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

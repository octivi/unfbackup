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
    raw = HTTPResponse(
        BytesIO(body),
        headers=headers,
        status=status,
        preload_content=False,
        enforce_content_length=False,
    )
    request = requests.Request("GET", "https://controller.example.com").prepare()
    return requests.adapters.HTTPAdapter().build_response(request, raw)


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
        backup = response(headers=headers, body=body)
        stdout, stderr = StringIO(), StringIO()
        with patch("unfbackup.requests.Session") as session_factory:
            session_context = session_factory.return_value
            session = session_context.__enter__.return_value
            session.request.side_effect = [
                response(headers={"X-CSRF-Token": "token"}),
                backup,
                response(status=logout_status),
            ]
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = unfbackup.main()

        self.assertEqual(session.request.call_count, 3)
        self.assertTrue(session.request.call_args_list[1].kwargs["stream"])
        self.assertEqual(session.request.call_args.kwargs["headers"], {"X-CSRF-Token": "token"})
        session_context.__exit__.assert_called_once()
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

# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class SchedulerDependencyTests(unittest.TestCase):
    def test_missing_compose_is_fatal_only_when_required(self):
        with TemporaryDirectory() as directory:
            env = dict(os.environ, PATH=directory)
            env.pop("UNFBACKUP_REQUIRE_COMPOSE", None)
            command = [sys.executable, "-m", "unittest", "-v", "test_scheduler.SchedulerTests"]

            optional = subprocess.run(command, env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(optional.returncode, 0, optional.stderr)
            self.assertIn("skipped", optional.stderr)

            required = subprocess.run(
                command, env=dict(env, UNFBACKUP_REQUIRE_COMPOSE="1"),
                capture_output=True, text=True, timeout=5,
            )
            self.assertNotEqual(required.returncode, 0, required.stderr)
            self.assertIn("Docker Compose CLI is unavailable", required.stderr)


class SchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker") or subprocess.run(
            ["docker", "compose", "version"], capture_output=True,
        ).returncode:
            if os.environ.get("UNFBACKUP_REQUIRE_COMPOSE") == "1":
                raise RuntimeError("Docker Compose CLI is unavailable")
            raise unittest.SkipTest("Docker Compose CLI is unavailable")

        # Render the actual service command with dummy credentials and no local .env.
        env = dict(os.environ, UNFBACKUP_USERNAME="test", UNFBACKUP_PASSWORD="test",
                   UNFBACKUP_CONTROLLER_URL="https://controller.example.invalid")
        env.pop("UNFBACKUP_INTERVAL", None)
        env.pop("UNFBACKUP_PASSWORD_FILE", None)
        cls.scheduler = cls.render_scheduler(env)
        cls.empty_interval_scheduler = cls.render_scheduler(dict(env, UNFBACKUP_INTERVAL=""))

    @staticmethod
    def render_scheduler(env):
        config = subprocess.check_output(
            ["docker", "compose", "--env-file", os.devnull, "config", "--format", "json"],
            cwd=Path(__file__).parent, env=env, text=True,
        )
        return json.loads(config)["services"]["scheduler"]

    def run_scheduler(self, interval, backup_status=0):
        shell, flag, script = self.scheduler["command"]
        # Stub the backup and sleep commands, stopping after the second wait.
        stubs = """
count=0
python() {
    printf 'backup\\n'
    return "$BACKUP_STATUS"
}
sleep() {
    printf 'sleep %s\\n' "$1"
    count=$((count + 1))
    if [ "$count" -eq 2 ]; then exit 0; fi
}
"""
        return subprocess.run(
            [shell, flag, stubs + script.replace("$$", "$")],
            env=dict(os.environ, UNFBACKUP_INTERVAL=interval, BACKUP_STATUS=str(backup_status)),
            capture_output=True, text=True, timeout=5,
        )

    def test_default_and_supported_intervals(self):
        default = self.scheduler["environment"]["UNFBACKUP_INTERVAL"]
        self.assertEqual(default, "1d")
        self.assertEqual(self.empty_interval_scheduler["environment"]["UNFBACKUP_INTERVAL"], "1d")
        for interval in (default, "1", "10s", "30m", "2h", "002d"):
            with self.subTest(interval=interval):
                result = self.run_scheduler(interval)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"backup\nsleep {interval}\n" * 2)
                self.assertEqual(result.stderr, "")

    def test_invalid_intervals_stop_before_backup(self):
        for interval in ("", "0", "00d", "-1", "1w", "1.5h", "1d\n2", " 1", "1ms"):
            with self.subTest(interval=interval):
                result = self.run_scheduler(interval)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("Invalid UNFBACKUP_INTERVAL", result.stderr)

    def test_failed_backup_is_followed_by_wait(self):
        result = self.run_scheduler("30m", backup_status=1)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "backup\nsleep 30m\n" * 2)
        self.assertEqual(result.stderr, "unfbackup run failed\n" * 2)

    def test_restart_attempts_are_bounded(self):
        self.assertEqual(self.scheduler["restart"], "on-failure:3")

    def test_password_sources_in_compose(self):
        env = dict(os.environ, UNFBACKUP_USERNAME="test",
                   UNFBACKUP_CONTROLLER_URL="https://controller.example.invalid")
        for password, password_file in (
            ("test", ""),
            ("", "/run/secrets/controller_password"),
            ("", ""),
            ("test", "/run/secrets/controller_password"),
        ):
            with self.subTest(password=password, password_file=password_file):
                config = subprocess.check_output(
                    ["docker", "compose", "--env-file", os.devnull, "--profile", "manual",
                     "config", "--format", "json"],
                    cwd=Path(__file__).parent,
                    env=dict(env, UNFBACKUP_PASSWORD=password, UNFBACKUP_PASSWORD_FILE=password_file),
                    text=True,
                )
                for service in json.loads(config)["services"].values():
                    self.assertEqual(service["environment"]["UNFBACKUP_PASSWORD"], password)
                    self.assertEqual(service["environment"]["UNFBACKUP_PASSWORD_FILE"], password_file)

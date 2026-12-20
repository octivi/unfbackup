# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def require_compose():
    if shutil.which("docker") and subprocess.run(
        ["docker", "compose", "version"], capture_output=True,
    ).returncode == 0:
        return
    message = "Docker Compose CLI is unavailable"
    if os.environ.get("UNFBACKUP_REQUIRE_COMPOSE") == "1":
        raise RuntimeError(message)
    raise unittest.SkipTest(message)


def render_services(env):
    config = subprocess.check_output(
        ["docker", "compose", "-f", "compose.yml", "--env-file", os.devnull, "--profile", "manual",
         "config", "--format", "json"],
        cwd=PROJECT_ROOT, env=env, text=True,
    )
    return json.loads(config)["services"]


class SchedulerDependencyTests(unittest.TestCase):
    def test_missing_compose_is_fatal_only_when_required(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"PATH": directory}, clear=True):
            with self.assertRaisesRegex(unittest.SkipTest, "Docker Compose CLI is unavailable"):
                require_compose()
            os.environ["UNFBACKUP_REQUIRE_COMPOSE"] = "1"
            with self.assertRaisesRegex(RuntimeError, "Docker Compose CLI is unavailable"):
                require_compose()


class SchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_compose()

        # Render both services with dummy credentials and no local .env or overrides.
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("UNFBACKUP_", "COMPOSE_"))
        }
        env.update(
            UNFBACKUP_USERNAME="test",
            UNFBACKUP_PASSWORD="test",
            UNFBACKUP_CONTROLLER_URL="https://controller.example.invalid",
        )
        cls.password_services = render_services(env)
        cls.secret_services = render_services(dict(
            env, UNFBACKUP_INTERVAL="", UNFBACKUP_PASSWORD="",
            UNFBACKUP_PASSWORD_FILE="/run/secrets/controller_password",
            UNFBACKUP_UID="1000", UNFBACKUP_GID="100",
        ))

    def run_scheduler(self, interval, backup_status=0, *, password="test-secret", password_file=""):
        shell, flag, script = self.password_services["scheduler"]["command"]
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
        # Convert escaped Compose dollars to the syntax seen by the container shell.
        return subprocess.run(
            [shell, flag, stubs + script.replace("$$", "$")],
            env=dict(
                os.environ, UNFBACKUP_INTERVAL=interval, BACKUP_STATUS=str(backup_status),
                UNFBACKUP_PASSWORD=password, UNFBACKUP_PASSWORD_FILE=password_file,
            ),
            capture_output=True, text=True, timeout=5,
        )

    def test_default_and_supported_intervals(self):
        default = self.password_services["scheduler"]["environment"]["UNFBACKUP_INTERVAL"]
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

    def test_invalid_password_sources_stop_before_backup(self):
        for password, password_file in (("", ""), ("test-secret", "/run/secrets/test-secret")):
            with self.subTest(password_set=bool(password), file_set=bool(password_file)):
                result = self.run_scheduler("1d", password=password, password_file=password_file)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("UNFBACKUP_PASSWORD", result.stderr)
                self.assertIn("UNFBACKUP_PASSWORD_FILE", result.stderr)
                self.assertNotIn("test-secret", result.stderr)

    def test_valid_password_sources_allow_repeated_backups(self):
        for password, password_file in (("test-secret", ""), ("", "/run/secrets/test-secret")):
            with self.subTest(password_set=bool(password), file_set=bool(password_file)):
                result = self.run_scheduler("1s", password=password, password_file=password_file)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "backup\nsleep 1s\n" * 2)
                self.assertEqual(result.stderr, "")

    def test_service_restart_policies(self):
        self.assertEqual(self.password_services["unfbackup"]["restart"], "no")
        self.assertEqual(self.password_services["scheduler"]["restart"], "unless-stopped")

    def test_service_environment_in_compose(self):
        for services, password, password_file, user in (
            (self.password_services, "test", "", "10001:10001"),
            (self.secret_services, "", "/run/secrets/controller_password", "1000:100"),
        ):
            for name in ("unfbackup", "scheduler"):
                with self.subTest(service=name, password_file=password_file):
                    service = services[name]
                    environment = service["environment"]
                    self.assertEqual(environment["UNFBACKUP_INTERVAL"], "1d")
                    self.assertEqual(environment["UNFBACKUP_PASSWORD"], password)
                    self.assertEqual(environment["UNFBACKUP_PASSWORD_FILE"], password_file)
                    self.assertEqual(service["user"], user)
                    self.assertFalse(service["build"].get("args"))
                    self.assertEqual(len(service["volumes"]), 1)
                    mount = service["volumes"][0]
                    self.assertEqual(mount["type"], "bind")
                    self.assertEqual(Path(mount["source"]), PROJECT_ROOT / "backup")
                    self.assertEqual(mount["target"], "/backup")

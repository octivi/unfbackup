# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class ReleaseTagTests(unittest.TestCase):
    invalid_tags = (
        "v01.02.03", "v01.2.3", "v1.02.3", "v1.2.03",
        "v1.2.3-rc.1", "v1.2.3-rc.1+build.2", "v1.2.3+build.2",
        "1.2.3", "V1.2.3", "v1.2", "v1.2.3.4", "v1.2.3\n",
    )

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.origin = self.root / "origin.git"
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "--initial-branch=main", "--bare", str(self.origin))
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "release@example.invalid")
        self.git("remote", "add", "origin", str(self.origin))
        (self.repo / "scripts").mkdir()
        shutil.copy2(Path(__file__).parent / "scripts/release", self.repo / "scripts/release")
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n")
        self.git("add", ".")
        self.git("commit", "-m", "Initial commit")
        self.git("push", "origin", "main")
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n\n## [1.2.3] - 2026-12-18\n\n- Fix a bug.\n")

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.env, text=True, stderr=subprocess.PIPE,
        ).strip()

    def release(self, *args):
        return subprocess.run(
            ["./scripts/release", *args], cwd=self.repo, env=self.env,
            capture_output=True, text=True,
        )

    def repository_state(self):
        return (
            self.git("show-ref"), self.git("write-tree"),
            self.git("status", "--porcelain"), self.git("ls-remote", "origin"),
        )

    def test_invalid_tags_leave_repositories_unchanged(self):
        before = self.repository_state()
        for tag in self.invalid_tags:
            with self.subTest(tag=tag):
                result = self.release(tag)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("stable vX.Y.Z", result.stderr)
                self.assertEqual(self.repository_state(), before)

    def test_check_tag_used_by_release_workflow(self):
        before = self.repository_state()
        for tag in ("v0.0.0", "v1.2.3", "v10.20.30"):
            with self.subTest(tag=tag):
                result = self.release("--check-tag", tag)
                self.assertEqual(result.returncode, 0, result.stderr)
        for tag in self.invalid_tags:
            with self.subTest(tag=tag):
                result = self.release("--check-tag", tag)
                self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.repository_state(), before)

    def test_stable_tag_is_published(self):
        result = self.release("v1.2.3")
        self.assertEqual(result.returncode, 0, result.stderr)
        commit = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("rev-parse", "v1.2.3^{commit}"), commit)
        self.assertEqual(self.git("cat-file", "-t", "v1.2.3"), "tag")
        self.assertEqual(self.git("--git-dir", str(self.origin), "rev-parse", "main"), commit)
        self.assertEqual(self.git("--git-dir", str(self.origin), "rev-parse", "v1.2.3^{commit}"), commit)

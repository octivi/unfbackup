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
    release_entry = "## [1.2.3] - 2026-12-18\n\n- Fix a bug.\n"
    previous_entry = "## [1.2.2] - 2026-12-17\n\n- Previous release.\n"
    readme_before = (
        "# Quick Start\n\nrelease_tag=v1.2.2\n\n"
        "# Docker\n\nrelease_tag=vX.Y.Z\n\n"
        "./scripts/release v1.3.0\n"
    )
    readme_after = readme_before.replace("release_tag=v1.2.2", "release_tag=v1.2.3").replace(
        "release_tag=vX.Y.Z", "release_tag=v1.2.3",
    )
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
        self.readme = self.repo / "README.md"
        self.readme.write_text(self.readme_before)
        self.git("add", ".")
        self.git("commit", "-m", "Initial commit")
        self.git("push", "origin", "main")
        self.changelog = self.repo / "CHANGELOG.md"
        self.changelog.write_text("# Changelog\n\n" + self.release_entry + "\n" + self.previous_entry)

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

    def release_and_check_publication(self):
        result = self.release("v1.2.3")
        self.assertEqual(result.returncode, 0, result.stderr)
        commit = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("rev-parse", "v1.2.3^{commit}"), commit)
        self.assertEqual(self.git("cat-file", "-t", "v1.2.3"), "tag")
        self.assertEqual(self.git("--git-dir", str(self.origin), "rev-parse", "main"), commit)
        self.assertEqual(self.git("--git-dir", str(self.origin), "rev-parse", "v1.2.3^{commit}"), commit)
        self.assertEqual(self.git("show", "v1.2.3:CHANGELOG.md"), self.changelog.read_text().strip())
        self.assertEqual(self.git("show", "v1.2.3:README.md"), self.readme_after.strip())

    def test_invalid_tags_leave_repositories_unchanged(self):
        before = self.repository_state()
        for tag in self.invalid_tags:
            with self.subTest(tag=tag):
                result = self.release(tag)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("stable vX.Y.Z", result.stderr)
                self.assertEqual(self.repository_state(), before)

    def test_check_tag(self):
        before = self.repository_state()
        for tag in ("v0.0.0", "v1.2.3", "v10.20.30"):
            with self.subTest(tag=tag):
                result = self.release("--check-tag", tag)
                self.assertEqual(result.returncode, 0, result.stderr)
        for tag in self.invalid_tags:
            with self.subTest(tag=tag):
                for option in ("--check-tag", "--check-changelog"):
                    result = self.release(option, tag)
                    self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.repository_state(), before)

    def test_invalid_changelogs_leave_repositories_unchanged(self):
        cases = {
            "missing file": None,
            "missing entry": self.previous_entry,
            "wrong first entry": self.previous_entry + "\n" + self.release_entry,
            "duplicate entry": self.release_entry + "\n" + self.release_entry,
            "duplicate alternate heading": (
                self.release_entry + "\n" + self.release_entry.replace("[1.2.3]", "v1.2.3")
            ),
            "missing date": "## [1.2.3]\n\n- Fix a bug.\n",
            "malformed date": self.release_entry.replace("2026-12-18", "2026-2-3"),
            "invalid calendar date": self.release_entry.replace("2026-12-18", "2026-02-30"),
            "empty notes": "## [1.2.3] - 2026-12-18\n\n  \n\n" + self.previous_entry,
            "only heading and link reference": (
                "## [1.2.3] - 2026-12-18\n\n### Fixed\n\n"
                "[1.2.3]: https://example.invalid/v1.2.3\n"
            ),
        }
        # A pending staged entry must survive a failed release as well.
        self.git("add", "CHANGELOG.md")
        for case, entry in cases.items():
            with self.subTest(case=case):
                if entry is None:
                    self.changelog.unlink()
                else:
                    self.changelog.write_text("# Changelog\n\n" + entry)
                before = self.repository_state()
                for args in (("v1.2.3",), ("--check-changelog", "v1.2.3")):
                    result = self.release(*args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("CHANGELOG.md", result.stderr)
                    self.assertEqual(self.repository_state(), before)

    def test_check_changelog_on_tagged_commit(self):
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "Prepare release notes")
        self.git("tag", "v1.2.3")
        self.git("checkout", "--detach", "v1.2.3")
        before = self.repository_state()
        result = self.release("--check-changelog", "v1.2.3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.repository_state(), before)

    def test_stable_tag_is_published(self):
        self.release_and_check_publication()

    def test_staged_changelog_can_be_released(self):
        self.git("add", "CHANGELOG.md")
        self.release_and_check_publication()

    def test_previously_committed_changelog_can_be_released(self):
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "Prepare release notes")
        self.release_and_check_publication()

    def test_unrelated_readme_edits_are_rejected(self):
        edited_readme = self.readme_before + "\nUnrelated changes.\n"
        self.readme.write_text(edited_readme)
        before = self.repository_state()
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("README.md", result.stderr)
        self.assertEqual(self.repository_state(), before)
        self.assertEqual(self.readme.read_text(), edited_readme)

    def test_retry_with_pending_generated_readme(self):
        self.readme.write_text(self.readme_after)
        self.release_and_check_publication()

    def test_retry_after_rejected_push(self):
        remote_before = self.git("ls-remote", "origin")
        hook = self.origin / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Push failed", result.stderr)
        self.assertEqual(self.git("ls-remote", "origin"), remote_before)
        commit = self.git("rev-parse", "HEAD")
        tag = self.git("rev-parse", "v1.2.3")
        hook.unlink()
        self.release_and_check_publication()
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)
        self.assertEqual(self.git("rev-parse", "v1.2.3"), tag)

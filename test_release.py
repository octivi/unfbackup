# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT

import os
import shutil
import subprocess
import time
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
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        template = self.root / "template"
        template.mkdir()
        self.env["GIT_TEMPLATE_DIR"] = str(template)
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
        notes = self.release_entry.replace(
            "- Fix a bug.", "### Fixed\n\n<!-- Internal note\n## [1.2.3]\n-->\n"
            "- <!-- Issue context -->Fix a bug.<!-- More context -->",
        )
        self.changelog.write_text("# Changelog\n\n" + notes + "\n" + self.previous_entry)

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.env, text=True, stderr=subprocess.PIPE,
            timeout=30,
        ).strip()

    def git_bytes(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.env, stderr=subprocess.PIPE,
            timeout=30,
        )

    def release(self, *args):
        return subprocess.run(
            ["./scripts/release", *args], cwd=self.repo, env=self.env,
            capture_output=True, text=True, timeout=30,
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
        result = self.release("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("push main and its annotated tag", result.stdout)
        self.assertEqual(self.release("--help", "v1.2.3").returncode, 2)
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
            "duplicate tab heading": (
                self.release_entry + "\n" + self.release_entry.replace("## ", "##\t")
            ),
            "duplicate indented heading": (
                self.release_entry + "\n" + self.release_entry.replace("## ", "  ##  ")
            ),
            "wrong first heading format": self.release_entry.replace("## ", "##\t"),
            "missing date": "## [1.2.3]\n\n- Fix a bug.\n",
            "malformed date": self.release_entry.replace("2026-12-18", "2026-2-3"),
            "invalid calendar date": self.release_entry.replace("2026-12-18", "2026-02-30"),
            "empty notes": "## [1.2.3] - 2026-12-18\n\n  \n\n" + self.previous_entry,
            "only heading and link reference": (
                "## [1.2.3] - 2026-12-18\n\n### Fixed\n\n"
                "[1.2.3]: https://example.invalid/v1.2.3\n"
            ),
        }
        heading = "## [1.2.3] - 2026-12-18\n\n"
        cases.update({
            "only comment": heading + "<!-- TODO -->\n",
            "only multiline comment": heading + "<!-- TODO\n- Fix a bug.\n-->\n",
            "category and comment": heading + "### Fixed\n\n<!-- TODO -->\n",
            "multiple comments": heading + "<!-- TODO --> <!-- More notes -->\n",
            "empty list markers": heading + "-\n+\n*\n1.\n2)\n",
            "empty list marker with comment": heading + "- <!-- TODO -->\n",
            "notes in next section": heading + self.previous_entry.replace("## ", "##\t"),
        })
        # Exercise the full release once per validation failure with unstaged notes.
        full_release_cases = {
            "missing file": "must be a regular file",
            "duplicate entry": "exactly one entry",
            "wrong first entry": "must start with",
            "invalid calendar date": "Invalid release date",
            "only comment": "has no release notes",
        }
        for case, entry in cases.items():
            with self.subTest(case=case):
                if entry is None:
                    self.changelog.unlink()
                else:
                    self.changelog.write_text("# Changelog\n\n" + entry)
                before = self.repository_state()
                options = [("--check-changelog", "v1.2.3")]
                if case in full_release_cases:
                    options.append(("v1.2.3",))
                for args in options:
                    result = self.release(*args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("CHANGELOG.md", result.stderr)
                    if len(args) == 1:
                        self.assertIn(full_release_cases[case], result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(self.repository_state(), before)
                    self.assertEqual(self.readme.read_text(), self.readme_before)
                    if entry is None:
                        self.assertFalse(self.changelog.exists())
                    else:
                        self.assertEqual(self.changelog.read_text(), "# Changelog\n\n" + entry)
                    self.assertFalse((self.repo / ".git/unfbackup-release.lock").exists())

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

    def assert_release_refused_without_changes(self, *messages):
        before = self.repository_state()
        head = self.git("rev-parse", "HEAD")
        staged = self.git_bytes("show", ":CHANGELOG.md")
        working = self.changelog.read_bytes()
        readme = self.readme.read_bytes()
        result = self.release("v1.2.3")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        for message in messages:
            self.assertIn(message, result.stderr)
        self.assertEqual(self.repository_state(), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git_bytes("show", ":CHANGELOG.md"), staged)
        self.assertEqual(self.changelog.read_bytes(), working)
        self.assertEqual(self.readme.read_bytes(), readme)
        self.assertFalse((self.repo / ".git/unfbackup-release.lock").exists())

    def reject_partially_staged_changelog_and_retry(self):
        head = self.git("rev-parse", "HEAD")
        working = self.changelog.read_text()
        self.changelog.write_text(working.replace("Fix a bug.", "Staging-only text."))
        self.git("add", "CHANGELOG.md")
        self.changelog.write_text(working)
        self.assertEqual(self.git("status", "--short", "--", "CHANGELOG.md"), "MM CHANGELOG.md")
        self.assert_release_refused_without_changes(
            "git diff --cached -- CHANGELOG.md", "git diff -- CHANGELOG.md",
        )
        self.git("add", "CHANGELOG.md")
        self.release_and_check_publication()
        self.assertEqual(self.git("rev-parse", "HEAD^"), head)

    def test_partially_staged_changelog_is_rejected(self):
        # The working tree may match HEAD while staged notes differ from both.
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "Prepare release notes")
        self.reject_partially_staged_changelog_and_retry()

    def test_partially_staged_changelog_after_rejected_commit(self):
        head = self.git("rev-parse", "HEAD")
        self.git("add", "CHANGELOG.md")
        hook = self.repo / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.readme.read_text(), self.readme_after)
        self.assertIn("Commit failed. Resolve the Git error and rerun release v1.2.3 to retry.", result.stderr)
        hook.unlink()
        self.reject_partially_staged_changelog_and_retry()

    def test_git_status_failure_leaves_repositories_unchanged(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        git_wrapper = bin_dir / "git"
        git_wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$*" = "status --porcelain=v1 -- CHANGELOG.md" ]; then exit 128; fi\n'
            'exec "$REAL_GIT" "$@"\n'
        )
        git_wrapper.chmod(0o755)
        self.env["REAL_GIT"] = shutil.which("git")
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env["PATH"]
        self.assert_release_refused_without_changes(
            "Cannot check changes to CHANGELOG.md (Git exit 128)",
        )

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

    def test_wrong_branch_is_rejected(self):
        self.git("checkout", "-b", "development")
        before = self.repository_state()
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Check out main first", result.stderr)
        self.assertEqual(self.repository_state(), before)
        self.assertEqual(self.git("branch", "--show-current"), "development")

    def test_changes_outside_release_files_are_rejected(self):
        path = self.repo / "scripts/release"
        original = path.read_text()
        for case in ("untracked", "unstaged", "staged"):
            with self.subTest(case=case):
                if case == "untracked":
                    changed = self.repo / "untracked.txt"
                    changed.write_text("Unrelated file\n")
                else:
                    changed = path
                    changed.write_text(original + "\n# Unrelated change\n")
                    if case == "staged":
                        self.git("add", "scripts/release")
                before = self.repository_state()
                contents = changed.read_bytes()
                result = self.release("v1.2.3")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("changes outside CHANGELOG.md", result.stderr)
                self.assertIn(str(changed.relative_to(self.repo)), result.stderr)
                self.assertEqual(self.repository_state(), before)
                self.assertEqual(changed.read_bytes(), contents)
                if case == "untracked":
                    changed.unlink()
                else:
                    self.git("restore", "--source=HEAD", "--staged", "--worktree", "scripts/release")

    def test_existing_incompatible_tags_are_rejected(self):
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "Prepare release notes")
        for case, args, message in (
            ("lightweight", ("v1.2.3",), "lightweight tag"),
            ("different commit", ("-a", "-m", "Old release", "v1.2.3", "HEAD^"),
             "already points to a different commit"),
        ):
            with self.subTest(case=case):
                self.git("tag", *args)
                before = self.repository_state()
                result = self.release("v1.2.3")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.repository_state(), before)
                self.git("tag", "-d", "v1.2.3")

    def test_existing_tag_with_changed_release_notes_is_rejected(self):
        self.release_and_check_publication()
        with self.changelog.open("a") as changelog:
            changelog.write("\n- Additional notes.\n")
        before = self.repository_state()
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Release files have changed", result.stderr)
        self.assertEqual(self.repository_state(), before)

    def test_existing_tag_with_outdated_readme_is_rejected(self):
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "chore: release v1.2.3")
        self.git("tag", "-a", "-m", "chore: release v1.2.3", "v1.2.3")
        self.assert_release_refused_without_changes("README.md", "v1.2.3")

    def test_existing_tag_with_wrong_commit_subject_is_rejected(self):
        self.readme.write_text(self.readme_after)
        self.git("add", "CHANGELOG.md", "README.md")
        self.git("commit", "-m", "Prepare release notes")
        self.git("tag", "-a", "-m", "Unrelated", "v1.2.3")
        self.assert_release_refused_without_changes("chore: release v1.2.3")

    def test_retry_after_failed_tag(self):
        self.git("config", "tag.gpgSign", "true")
        self.git("config", "gpg.program", "false")
        remote_before = self.git("ls-remote", "origin")
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        commit = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "chore: release v1.2.3")
        self.assertEqual(self.git("ls-remote", "origin"), remote_before)
        self.git("config", "--unset", "tag.gpgSign")
        self.git("config", "--unset", "gpg.program")
        self.release_and_check_publication()
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)

    def test_retry_after_rejected_push(self):
        remote_before = self.git("ls-remote", "origin")
        hook = self.origin / "hooks/update"
        hook.parent.mkdir(exist_ok=True)
        # Reject only the tag. Atomic push must also leave main unchanged.
        hook.write_text('#!/bin/sh\n[ "$1" != refs/tags/v1.2.3 ]\n')
        hook.chmod(0o755)
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Push failed", result.stderr)
        self.assertIn("atomic push failure", result.stderr)
        self.assertEqual(self.git("ls-remote", "origin"), remote_before)
        commit = self.git("rev-parse", "HEAD")
        tag = self.git("rev-parse", "v1.2.3")
        hook.unlink()
        self.release_and_check_publication()
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)
        self.assertEqual(self.git("rev-parse", "v1.2.3"), tag)
        self.assertEqual(self.git("--git-dir", str(self.origin), "rev-parse", "v1.2.3"), tag)
        before = self.repository_state()
        self.release_and_check_publication()
        self.assertEqual(self.repository_state(), before)

    def test_parallel_releases_are_serialized(self):
        hook = self.origin / "hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        ready = self.root / "push-ready"
        proceed = self.root / "push-proceed"
        env = dict(self.env, RELEASE_READY=str(ready), RELEASE_PROCEED=str(proceed))
        hook.write_text(
            '#!/bin/sh\n'
            'touch "$RELEASE_READY"\n'
            'while [ ! -f "$RELEASE_PROCEED" ]; do sleep 0.05; done\n'
        )
        hook.chmod(0o755)
        remote_before = self.git("ls-remote", "origin")
        with subprocess.Popen(
            ["./scripts/release", "v1.2.3"], cwd=self.repo, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as first:
            try:
                deadline = time.monotonic() + 15
                while not ready.exists() and first.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), "First release did not reach the push hook")
                before = self.repository_state()
                self.assertEqual(self.git("ls-remote", "origin"), remote_before)
                second = self.release("v1.2.3")
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("Cannot acquire the release lock", second.stderr)
                self.assertEqual(self.repository_state(), before)
            finally:
                proceed.touch()
                try:
                    _, stderr = first.communicate(timeout=30)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.communicate()
                    raise
            self.assertEqual(first.returncode, 0, stderr)
        self.assertFalse((self.repo / ".git/unfbackup-release.lock").exists())
        self.assertEqual(
            self.git("--git-dir", str(self.origin), "show-ref", "--heads", "--tags"),
            self.git("show-ref", "--heads", "--tags"),
        )
        hook.unlink()
        # A later invocation can acquire the lock and reuse the published release.
        before = self.repository_state()
        self.release_and_check_publication()
        self.assertEqual(self.repository_state(), before)

# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ReleaseTestCase(unittest.TestCase):
    release_entry = "## [1.2.3] - 2026-12-18\n\n- Fix a bug.\n"
    reference = "[1.2.3]: https://github.com/octivi/unfbackup/releases/tag/v1.2.3\n"
    previous_entry = "## [1.2.2] - 2026-12-17\n\n- Previous release.\n"

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        (self.repo / "scripts").mkdir()
        shutil.copy2(PROJECT_ROOT / "scripts/release", self.repo / "scripts/release")
        self.changelog = self.repo / "CHANGELOG.md"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")

    def release(self, *args):
        return subprocess.run(
            ["./scripts/release", *args], cwd=self.repo, env=self.env,
            capture_output=True, text=True, timeout=30,
        )


class ReleaseCheckTests(ReleaseTestCase):
    def test_help(self):
        result = self.release("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("push main and its annotated tag", result.stdout)
        self.assertEqual(self.release("--help", "v1.2.3").returncode, 2)

    def test_check_tag(self):
        for tag in ("v0.0.0", "v1.2.3", "v10.20.30"):
            with self.subTest(tag=tag):
                result = self.release("--check-tag", tag)
                self.assertEqual(result.returncode, 0, result.stderr)
        for tag in (
            "v01.02.03", "v01.2.3", "v1.02.3", "v1.2.03",
            "v1.2.3-rc.1", "v1.2.3-rc.1+build.2", "v1.2.3+build.2",
            "1.2.3", "V1.2.3", "v1.2", "v1.2.3.4", "v1.2.3\n",
        ):
            with self.subTest(tag=tag):
                result = self.release("--check-tag", tag)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("stable vX.Y.Z", result.stderr)

    def test_check_changelog_rejects_invalid_tag(self):
        result = self.release("--check-changelog", "v01.2.3")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("stable vX.Y.Z", result.stderr)

    def test_check_changelog_with_comments(self):
        notes = self.release_entry.replace(
            "- Fix a bug.", "### Fixed\n\n<!-- Internal note\n## [1.2.3]\n-->\n"
            "- <!-- Issue context -->Fix a bug.<!-- More context -->",
        )
        self.changelog.write_text("# Changelog\n\n" + notes + "\n" + self.previous_entry + "\n<!--\n" + self.reference + "-->\n" + self.reference)
        result = self.release("--check-changelog", "v1.2.3")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_changelog_link_references(self):
        for reference in (
            "",
            "<!--\n" + self.reference + "-->\n",
            self.reference + self.reference,
            self.reference.replace("unfbackup", "bash-boilerplate"),
        ):
            with self.subTest(reference=reference):
                content = self.release_entry + "\n" + self.previous_entry + "\n" + reference
                self.changelog.write_text(content)
                result = self.release("--check-changelog", "v1.2.3")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("link reference", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.changelog.read_text(), content)

    def test_invalid_changelogs(self):
        heading = "## [1.2.3] - 2026-12-18\n\n"
        cases = {
            "missing file": (None, "must be a regular file"),
            "missing entry": (self.previous_entry, "exactly one entry"),
            "wrong first entry": (
                self.previous_entry + "\n" + self.release_entry, "must start with",
            ),
            "duplicate entry": (
                self.release_entry + "\n" + self.release_entry, "exactly one entry",
            ),
            "duplicate alternate heading": (
                self.release_entry + "\n" + self.release_entry.replace("[1.2.3]", "v1.2.3"),
                "exactly one entry",
            ),
            "duplicate tab heading": (
                self.release_entry + "\n" + self.release_entry.replace("## ", "##\t"),
                "exactly one entry",
            ),
            "duplicate indented heading": (
                self.release_entry + "\n" + self.release_entry.replace("## ", "  ##  "),
                "exactly one entry",
            ),
            "wrong first heading format": (
                self.release_entry.replace("## ", "##\t"), "must start with",
            ),
            "missing date": ("## [1.2.3]\n\n- Fix a bug.\n", "must start with"),
            "malformed date": (
                self.release_entry.replace("2026-12-18", "2026-2-3"), "Invalid release date",
            ),
            "invalid calendar date": (
                self.release_entry.replace("2026-12-18", "2026-02-30"), "Invalid release date",
            ),
            "empty notes": (heading + "  \n\n" + self.previous_entry, "has no release notes"),
            "only heading and link reference": (
                heading + "### Fixed\n\n"
                "[1.2.3]: https://example.invalid/v1.2.3\n",
                "has no release notes",
            ),
            "only comment": (heading + "<!-- TODO -->\n", "has no release notes"),
            "only multiline comment": (
                heading + "<!-- TODO\n- Fix a bug.\n-->\n", "has no release notes",
            ),
            "category and comment": (
                heading + "### Fixed\n\n<!-- TODO -->\n", "has no release notes",
            ),
            "multiple comments": (
                heading + "<!-- TODO --> <!-- More notes -->\n", "has no release notes",
            ),
            "empty list markers": (
                heading + "-\n+\n*\n1.\n2)\n", "has no release notes",
            ),
            "empty list marker with comment": (
                heading + "- <!-- TODO -->\n", "has no release notes",
            ),
            "notes in next section": (
                heading + self.previous_entry.replace("## ", "##\t"), "has no release notes",
            ),
        }
        for case, (entry, message) in cases.items():
            with self.subTest(case=case):
                if entry is None:
                    self.changelog.unlink(missing_ok=True)
                else:
                    self.changelog.write_text("# Changelog\n\n" + entry)
                result = self.release("--check-changelog", "v1.2.3")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("CHANGELOG.md", result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
                if entry is None:
                    self.assertFalse(self.changelog.exists())
                else:
                    self.assertEqual(self.changelog.read_text(), "# Changelog\n\n" + entry)


class ReleaseTagTests(ReleaseTestCase):
    readme_before = (
        "# Quick Start\n\nrelease_tag=v1.2.2\n\n"
        "# Docker\n\nrelease_tag=vX.Y.Z\n\n"
        "./scripts/release v1.3.0\n"
    )
    readme_after = readme_before.replace("release_tag=v1.2.2", "release_tag=v1.2.3").replace(
        "release_tag=vX.Y.Z", "release_tag=v1.2.3",
    )

    def setUp(self):
        super().setUp()
        shutil.copy2(PROJECT_ROOT / "scripts/prettify", self.repo / "scripts/prettify")
        shutil.copy2(PROJECT_ROOT / ".prettierrc.yml", self.repo / ".prettierrc.yml")
        self.origin = self.root / "origin.git"
        template = self.root / "template"
        template.mkdir()
        self.env["GIT_TEMPLATE_DIR"] = str(template)
        self.git("init", "--initial-branch=main", "--bare", str(self.origin))
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "release@example.invalid")
        self.git("remote", "add", "origin", str(self.origin))
        self.changelog.write_text("# Changelog\n")
        self.readme = self.repo / "README.md"
        self.readme.write_text(self.readme_before)
        self.git("add", ".")
        self.git("commit", "-m", "Initial commit")
        self.git("push", "origin", "main")
        self.changelog.write_text("# Changelog\n\n" + self.release_entry + "\n" + self.previous_entry + "\n" + self.reference)

    def git(self, *args):
        return self.git_bytes(*args).decode().strip()

    def git_bytes(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.env, stderr=subprocess.PIPE,
            timeout=30,
        )

    def repository_state(self):
        return (
            self.git("show-ref", "--head"), self.git("write-tree"),
            self.git_bytes("status", "--porcelain"), self.git("ls-remote", "origin"),
            self.changelog.read_bytes(), self.readme.read_bytes(),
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
        self.assertEqual(self.git_bytes("show", "v1.2.3:README.md"), self.readme_after.encode())
        return result

    def test_invalid_tag_leaves_repositories_unchanged(self):
        self.assert_release_refused_without_changes(
            "stable vX.Y.Z", tag="v01.2.3", returncode=2,
        )

    def test_invalid_changelog_leaves_repositories_unchanged(self):
        # Leave the invalid notes unstaged so their content alone must prevent the release.
        self.changelog.write_text(self.release_entry.replace("- Fix a bug.", "<!-- TODO -->"))
        self.assert_release_refused_without_changes(
            "CHANGELOG.md release entry for 1.2.3 has no release notes.",
        )

    def test_invalid_link_leaves_repositories_unchanged(self):
        self.changelog.write_text(self.release_entry + "\n" + self.previous_entry)
        self.assert_release_refused_without_changes("link reference")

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
        source = (PROJECT_ROOT / "README.md").read_bytes()
        self.readme.write_bytes(source)
        self.git("add", "README.md")
        self.git("commit", "-m", "Use project README")

        lines = source.splitlines(keepends=True)
        assignments = [index for index, line in enumerate(lines) if line.startswith(b"release_tag=")]
        self.assertEqual(len(assignments), 2)
        for index in assignments:
            lines[index] = b"release_tag=v1.2.3\n"
        self.readme_after = subprocess.check_output(
            ["prettier", "--stdin-filepath", "README.md"], input=b"".join(lines),
            cwd=self.repo, env=self.env, timeout=30,
        ).decode()
        self.release_and_check_publication()

    def test_release_formats_only_release_files(self):
        self.readme.write_text(self.readme_before + "\n-    Example.\n")
        other_file = self.repo / "other.yaml"
        other_file.write_text("items: [1,2]\n")
        self.git("add", "README.md", "other.yaml")
        self.git("commit", "-m", "Unformatted project files")
        self.changelog.write_text(self.changelog.read_text().replace("- Fix a bug.", "-    Fix a bug."))
        self.readme_after += "\n- Example.\n"
        self.release_and_check_publication()
        self.assertIn("- Fix a bug.", self.changelog.read_text())
        self.assertNotIn("-    Fix a bug.", self.changelog.read_text())
        self.assertEqual(other_file.read_text(), "items: [1,2]\n")

    def test_retry_after_formatting_staged_changelog_and_readme(self):
        self.readme.write_text(self.readme_before + "\n-    Example.\n")
        self.git("add", "README.md")
        self.git("commit", "-m", "Unformatted README")
        self.changelog.write_text(self.changelog.read_text().replace("- Fix a bug.", "-    Fix a bug."))
        self.git("add", "CHANGELOG.md")
        self.readme_after += "\n- Example.\n"
        hook = self.repo / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Commit failed", result.stderr)
        self.assertEqual(self.readme.read_text(), self.readme_after)
        self.assertEqual(self.git("status", "--short", "--", "CHANGELOG.md"), "MM CHANGELOG.md")
        hook.unlink()
        self.release_and_check_publication()

    def test_retry_after_failed_formatting(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        prettier = bin_dir / "prettier"
        prettier.write_text('#!/bin/sh\n[ "$1" = --version ]\n')
        prettier.chmod(0o755)
        old_path = self.env["PATH"]
        self.env["PATH"] = str(bin_dir) + os.pathsep + old_path
        head = self.git("rev-parse", "HEAD")
        remote_before = self.git("ls-remote", "origin")
        result = self.release("v1.2.3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Formatting failed", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("tag"), "")
        self.assertEqual(self.git("ls-remote", "origin"), remote_before)
        self.assertFalse((self.repo / ".git/unfbackup-release.lock").exists())
        self.env["PATH"] = old_path
        self.release_and_check_publication()

    def test_staged_changelog_can_be_released(self):
        self.git("add", "CHANGELOG.md")
        self.release_and_check_publication()

    def test_previously_committed_changelog_can_be_released(self):
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-m", "Prepare release notes")
        self.release_and_check_publication()

    def assert_release_refused_without_changes(self, *messages, tag="v1.2.3", returncode=1):
        before = self.repository_state()
        result = self.release(tag)
        self.assertEqual(result.returncode, returncode, result.stderr)
        self.assertEqual(result.stdout, "")
        for message in messages:
            self.assertIn(message, result.stderr)
        self.assertEqual(self.repository_state(), before)
        self.assertFalse((self.repo / ".git/unfbackup-release.lock").exists())

    def reject_partially_staged_changelog_and_retry(self):
        head = self.git("rev-parse", "HEAD")
        working = self.changelog.read_text()
        self.changelog.write_text(working.replace("Fix a bug.", "Staging-only text."))
        self.git("add", "CHANGELOG.md")
        self.changelog.write_text(working)
        self.assertEqual(self.git("status", "--short", "--", "CHANGELOG.md"), "MM CHANGELOG.md")
        staged = self.git_bytes("show", ":CHANGELOG.md")
        self.assert_release_refused_without_changes(
            "git diff --cached -- CHANGELOG.md", "git diff -- CHANGELOG.md",
        )
        self.assertEqual(self.git_bytes("show", ":CHANGELOG.md"), staged)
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
        self.readme.write_text(self.readme_before + "\nUnrelated changes.\n")
        self.assert_release_refused_without_changes("Commit or set aside changes to README.md")

    def test_retry_with_pending_generated_readme(self):
        self.readme.write_text(self.readme_after)
        self.release_and_check_publication()

    def test_wrong_branch_is_rejected(self):
        self.git("checkout", "-b", "development")
        self.assert_release_refused_without_changes("Check out main first")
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
                contents = changed.read_bytes()
                self.assert_release_refused_without_changes(
                    "changes outside CHANGELOG.md", str(changed.relative_to(self.repo)),
                )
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
                self.assert_release_refused_without_changes(message)
                self.git("tag", "-d", "v1.2.3")

    def test_existing_tag_with_changed_release_notes_is_rejected(self):
        self.release_and_check_publication()
        with self.changelog.open("a") as changelog:
            changelog.write("\n- Additional notes.\n")
        self.assert_release_refused_without_changes("Release files have changed")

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
        self.env["RELEASE_TEST_NESTED"] = "0"
        hook = self.repo / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(
            '#!/bin/sh\n'
            'if [ "${RELEASE_TEST_NESTED:-}" = 1 ]; then exit 0; fi\n'
            'RELEASE_TEST_NESTED=1 ./scripts/release v1.2.3 </dev/null\n'
            '[ "$?" -eq 1 ]\n'
        )
        hook.chmod(0o755)
        # A nested push must fail on the lock while the first push is still pending.
        result = self.release_and_check_publication()
        self.assertIn("Cannot acquire the release lock", result.stderr)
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

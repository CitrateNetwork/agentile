"""bootstrap.sh must commit only the files it generates.

Runs the real ``bootstrap.sh --non-interactive`` inside a throwaway copy of
the skeleton (its own git repo, HOME and git config isolated) with unrelated
files planted in the adopter's tree, then inspects what was committed and
what is staged. Nothing outside the temp dir is touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _git(cwd: Path, *args: str, env: dict) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


class BootstrapStagesOnlyGeneratedFiles(unittest.TestCase):
    PLANTED = ("local-notes.txt", "private/creds.json")

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ag-boot-"))
        self.proj = self.tmp / "proj"
        home = self.tmp / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "LC_ALL": "C",
        }
        tracked = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO, check=True, capture_output=True
        ).stdout.decode().split("\0")
        for rel in filter(None, tracked):
            src = REPO / rel
            if not src.is_file():
                continue
            dst = self.proj / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        _git(self.proj, "init", "-q", "-b", "main", env=self.env)
        _git(self.proj, "add", "-A", env=self.env)
        _git(self.proj, "commit", "-q", "-m", "skeleton", env=self.env)
        for rel in self.PLANTED:
            p = self.proj / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("not part of the bootstrap\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _run_bootstrap(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.proj / "bootstrap.sh"), "--non-interactive",
             "--project-name=demo", "--no-hooks"],
            cwd=self.proj, env=self.env, capture_output=True, text=True,
        )

    def test_planted_files_are_neither_committed_nor_staged(self) -> None:
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        committed = set(_git(self.proj, "ls-tree", "-r", "--name-only", "HEAD",
                             env=self.env).split())
        staged = set(_git(self.proj, "diff", "--cached", "--name-only",
                          env=self.env).split())
        for rel in self.PLANTED:
            self.assertFalse(rel in committed, f"{rel} was committed by bootstrap")
            self.assertFalse(rel in staged, f"{rel} was staged by bootstrap")
            self.assertTrue((self.proj / rel).is_file(), f"{rel} was removed")

    def test_generated_files_are_still_committed(self) -> None:
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        changed = set(_git(self.proj, "show", "--name-only", "--format=", "HEAD",
                           env=self.env).split())
        for rel in (".agentile/CONFIG.md", "CLAUDE.md",
                    ".agentile/coverage/baseline.json"):
            self.assertIn(rel, changed)
        self.assertTrue(any(p.startswith(".agentile/sprints/active/") and
                            "YYYY-XX-XX" not in p for p in changed), changed)
        # The whole rename lands in the commit: the placeholder is gone from
        # HEAD and nothing bootstrap wrote is left staged behind it.
        self.assertFalse(any("YYYY-XX-XX" in p for p in self._committed()),
                         "the Sprint 0 placeholder is still in HEAD")
        self.assertEqual(self._staged(), set(), "bootstrap left changes staged")

    def _committed(self) -> set:
        return set(_git(self.proj, "ls-tree", "-r", "--name-only", "HEAD",
                        env=self.env).split())

    def _staged(self) -> set:
        return set(_git(self.proj, "diff", "--cached", "--name-only",
                        env=self.env).split())

    def test_prestaged_file_is_not_committed_and_stays_staged(self) -> None:
        # The commit must hold bootstrap's paths only, whatever the adopter
        # had already staged; their staged change is kept, not dropped.
        staged = self.proj / "staged-secret.txt"
        staged.write_text("staged before bootstrap\n")
        _git(self.proj, "add", "--", "staged-secret.txt", env=self.env)
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("staged-secret.txt", self._committed(),
                         "a file staged before bootstrap was committed")
        self.assertIn("staged-secret.txt", self._staged(),
                      "the adopter's staged change was dropped from the index")
        changed = set(_git(self.proj, "show", "--name-only", "--format=", "HEAD",
                           env=self.env).split())
        self.assertIn(".agentile/CONFIG.md", changed, "bootstrap commit missing")

    PREEXISTING = (
        "CLAUDE.md",
        ".agentile/CONFIG.md",
        ".agentile/PRODUCT_SPEC.md",
        ".agentile/coverage/BASELINE.md",
        ".agentile/coverage/baseline.json",
    )

    def test_files_left_in_place_are_not_committed(self) -> None:
        # Bootstrap says "already exists; leaving in place" for these. A file
        # it did not write is the adopter's (e.g. private notes in CLAUDE.md)
        # and must not be staged or committed.
        for rel in self.PREEXISTING:
            p = self.proj / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"adopter's own {rel}\n")
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CLAUDE.md already exists; leaving in place", r.stdout)
        committed, staged = self._committed(), self._staged()
        for rel in self.PREEXISTING:
            with self.subTest(rel=rel):
                self.assertNotIn(rel, committed, f"{rel} was committed")
                self.assertNotIn(rel, staged, f"{rel} was staged")
                self.assertEqual((self.proj / rel).read_text(),
                                 f"adopter's own {rel}\n", f"{rel} was rewritten")
        self.assertTrue(any(p.startswith(".agentile/sprints/active/") and
                            "YYYY-XX-XX" not in p for p in committed),
                        "the generated Sprint 0 rename was not committed")

    PLACEHOLDER = ".agentile/sprints/active/YYYY-XX-XX-sprint-0-bootstrap"

    def _assert_rename_skipped(self, r: subprocess.CompletedProcess) -> None:
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("leaving the Sprint 0 placeholder in place", r.stdout)
        self.assertTrue((self.proj / self.PLACEHOLDER / "SPRINT.md").is_file())
        changed = set(_git(self.proj, "show", "--name-only", "--format=", "HEAD",
                           env=self.env).split())
        self.assertFalse([p for p in changed if "sprint-0-bootstrap" in p], changed)

    def test_a_note_inside_the_sprint_placeholder_is_not_committed(self) -> None:
        # A rename would move the adopter's note with the directory; bootstrap
        # leaves a placeholder that holds anything of theirs alone.
        (self.proj / self.PLACEHOLDER / "my-notes.md").write_text("private\n")
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)
        self.assertTrue((self.proj / self.PLACEHOLDER / "my-notes.md").is_file())
        self.assertNotIn(f"{self.PLACEHOLDER}/my-notes.md", self._committed())

    def test_a_staged_note_inside_the_sprint_placeholder_stays_staged(self) -> None:
        rel = f"{self.PLACEHOLDER}/staged-notes.md"
        (self.proj / rel).write_text("private, staged\n")
        _git(self.proj, "add", "--", rel, env=self.env)
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)
        self.assertFalse([p for p in self._committed() if p.endswith("staged-notes.md")],
                         "a staged note inside the placeholder was committed")
        self.assertIn(rel, self._staged(), "the adopter's staged note was moved or dropped")

    def test_untracked_sprint_md_beside_a_tracked_file_is_not_lost(self) -> None:
        # Copy-in adoption: the placeholder holds a tracked file of the
        # project's and an untracked SPRINT.md from the skeleton. A rename
        # that commits only the tracked file would drop SPRINT.md's edit and
        # the rerun would skip it; bootstrap leaves the placeholder instead.
        _git(self.proj, "rm", "-q", "--cached", "--", f"{self.PLACEHOLDER}/SPRINT.md", env=self.env)
        (self.proj / self.PLACEHOLDER / "TEAM.md").write_text("tracked\n")
        _git(self.proj, "add", "--", f"{self.PLACEHOLDER}/TEAM.md", env=self.env)
        _git(self.proj, "commit", "-q", "-m", "copy-in", env=self.env)
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)

    def test_index_directory_is_not_committed(self) -> None:
        # The regenerable index is not bootstrap's to commit; an adopter's
        # edit to a tracked file there stays theirs.
        (self.proj / ".agentile/INDEX/.gitkeep").write_text("adopter edit\n")
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        changed = set(_git(self.proj, "show", "--name-only", "--format=", "HEAD",
                           env=self.env).split())
        self.assertFalse([p for p in changed if p.startswith(".agentile/INDEX/")], changed)
        self.assertNotIn(".agentile/INDEX/.gitkeep", self._staged())

    def test_seeded_settings_stay_local(self) -> None:
        # .claude/settings.json is documented as gitignored: it is seeded
        # locally and never staged or committed.
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.proj / ".claude/settings.json").is_file(), "settings not seeded")
        self.assertNotIn(".claude/settings.json", self._committed())
        self.assertNotIn(".claude/settings.json", self._staged())
        ignored = subprocess.run(["git", "check-ignore", "-q", ".claude/settings.json"],
                                 cwd=self.proj, env=self.env)
        self.assertEqual(ignored.returncode, 0, ".claude/settings.json is not gitignored")

    def test_a_staging_error_stops_before_the_commit(self) -> None:
        # A generated file that cannot be staged (here a failing clean
        # filter) must not produce a partial bootstrap commit.
        (self.proj / ".gitattributes").write_text("CLAUDE.md filter=boom\n")
        _git(self.proj, "config", "filter.boom.clean", "false", env=self.env)
        _git(self.proj, "config", "filter.boom.required", "true", env=self.env)
        head = _git(self.proj, "rev-parse", "HEAD", env=self.env).strip()
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0, "bootstrap reported success after a staging error")
        self.assertIn("CLAUDE.md", r.stderr)
        self.assertEqual(_git(self.proj, "rev-parse", "HEAD", env=self.env).strip(), head,
                         "bootstrap committed a subset after a staging error")

    def test_a_staged_target_missing_from_disk_is_left_alone(self) -> None:
        # The adopter staged their own CLAUDE.md and then removed the working
        # copy. Bootstrap must not regenerate it over their staged version.
        (self.proj / "CLAUDE.md").write_text("adopter's staged CLAUDE.md\n")
        _git(self.proj, "add", "--", "CLAUDE.md", env=self.env)
        (self.proj / "CLAUDE.md").unlink()
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("CLAUDE.md", self._committed())
        self.assertEqual(_git(self.proj, "show", ":CLAUDE.md", env=self.env),
                         "adopter's staged CLAUDE.md\n", "the staged CLAUDE.md was replaced")
        self.assertFalse((self.proj / "CLAUDE.md").exists(), "CLAUDE.md was regenerated")

    def test_an_ignored_rename_destination_skips_the_rename(self) -> None:
        exclude = self.proj / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write(".agentile/sprints/active/2*-sprint-0-bootstrap/\n")
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)
        self.assertFalse([p for p in self._staged() if "sprint-0-bootstrap" in p])

    def test_a_staged_deletion_of_a_target_is_kept(self) -> None:
        # CLAUDE.md is committed, and the adopter has staged its removal.
        (self.proj / "CLAUDE.md").write_text("committed CLAUDE.md\n")
        _git(self.proj, "add", "--", "CLAUDE.md", env=self.env)
        _git(self.proj, "commit", "-q", "-m", "claude", env=self.env)
        _git(self.proj, "rm", "-q", "--", "CLAUDE.md", env=self.env)
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.proj / "CLAUDE.md").exists(), "CLAUDE.md was regenerated")
        self.assertIn("CLAUDE.md", self._staged(), "the staged deletion was cancelled")

    def test_an_index_only_dated_destination_skips_the_rename(self) -> None:
        # Copy-in: the placeholder is untracked, and the adopter staged their
        # own dated SPRINT.md, then removed its working copy.
        _git(self.proj, "rm", "-q", "-r", "--cached", "--", self.PLACEHOLDER, env=self.env)
        _git(self.proj, "commit", "-q", "-m", "untrack placeholder", env=self.env)
        import datetime
        day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        dated = f".agentile/sprints/active/{day}-sprint-0-bootstrap/SPRINT.md"
        (self.proj / dated).parent.mkdir(parents=True)
        (self.proj / dated).write_text("adopter's own sprint\n")
        _git(self.proj, "add", "--", dated, env=self.env)
        shutil.rmtree((self.proj / dated).parent)
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(_git(self.proj, "show", f":{dated}", env=self.env),
                         "adopter's own sprint\n", "the staged dated SPRINT.md was replaced")
        self.assertNotIn(dated, self._committed())

    def test_recovery_commands_quote_each_path(self) -> None:
        import shlex
        odd = f"{self.PLACEHOLDER}/notes; touch PWNED.md"
        (self.proj / odd).write_text("tracked\n")
        _git(self.proj, "add", "--", odd, env=self.env)
        _git(self.proj, "commit", "-q", "-m", "odd name", env=self.env)
        (self.proj / ".gitattributes").write_text("CLAUDE.md filter=boom\n")
        _git(self.proj, "config", "filter.boom.clean", "false", env=self.env)
        _git(self.proj, "config", "filter.boom.required", "true", env=self.env)
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0)
        commit_lines = [l.strip() for l in r.stderr.splitlines() if l.strip().startswith("git commit --only")]
        self.assertEqual(len(commit_lines), 1, r.stderr)
        argv = shlex.split(commit_lines[0])
        self.assertIn(":(literal)CLAUDE.md", argv)
        renamed = [a for a in argv if a.startswith(":(literal)") and a.endswith("/notes; touch PWNED.md")]
        self.assertEqual(len(renamed), 2, f"paths not quoted one per argument: {argv}")

    def test_paths_are_literal_pathspecs(self) -> None:
        # A recorded path with glob characters must match only itself, in
        # bootstrap's own git calls and in the commands it prints.
        star = f"{self.PLACEHOLDER}/a*.md"
        (self.proj / star).write_text("tracked\n")
        _git(self.proj, "add", "--", star, env=self.env)
        _git(self.proj, "commit", "-q", "-m", "glob name", env=self.env)
        # A file only a glob would match, staged outside bootstrap's paths.
        other = "a-staged.md"
        (self.proj / other).write_text("adopter\n")
        _git(self.proj, "add", "--", other, env=self.env)
        (self.proj / ".gitattributes").write_text("CLAUDE.md filter=boom\n")
        _git(self.proj, "config", "filter.boom.clean", "false", env=self.env)
        _git(self.proj, "config", "filter.boom.required", "true", env=self.env)
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0)
        import shlex
        printed = [l.strip() for l in r.stderr.splitlines() if l.strip().startswith("git ")]
        self.assertTrue(printed, r.stderr)
        for line in printed:
            paths = shlex.split(line.split(" -- ", 1)[1])
            self.assertTrue(paths and all(a.startswith(":(literal)") for a in paths), line)

    def test_commit_hooks_still_see_their_globs(self) -> None:
        # Bootstrap's literal paths must not leak into hooks: the Rule-12
        # frontmatter hook selects files with a glob pathspec, and a commit
        # of a frontmatter-less .agentile doc must still be refused.
        tpl = self.proj / ".agentile/coverage/BASELINE.md.template"
        text = tpl.read_text()
        tpl.write_text(text.split("---\n", 2)[2])
        _git(self.proj, "add", "--", str(tpl.relative_to(self.proj)), env=self.env)
        _git(self.proj, "commit", "-q", "--no-verify", "-m", "no frontmatter", env=self.env)
        hooks = Path(_git(self.proj, "rev-parse", "--git-path", "hooks", env=self.env).strip())
        hooks = hooks if hooks.is_absolute() else self.proj / hooks
        hooks.mkdir(parents=True, exist_ok=True)
        hook = hooks / "pre-commit"
        hook.write_text('#!/usr/bin/env bash\nexec "$(git rev-parse --show-toplevel)/.claude/hooks/pre-commit-frontmatter.sh" "$@"\n')
        hook.chmod(0o755)
        head = _git(self.proj, "rev-parse", "HEAD", env=self.env).strip()
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0, "the frontmatter hook did not block the commit")
        self.assertEqual(_git(self.proj, "rev-parse", "HEAD", env=self.env).strip(), head)

    def test_an_adopter_backup_file_survives_templating(self) -> None:
        bak = self.proj / ".agentile/CONFIG.md.bak"
        bak.write_text("adopter's backup\n")
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(bak.is_file(), "bootstrap deleted the adopter's CONFIG.md.bak")
        self.assertEqual(bak.read_text(), "adopter's backup\n")

    def test_a_dangling_symlink_target_is_left_alone(self) -> None:
        outside = self.tmp / "outside" / "baseline.json"
        outside.parent.mkdir()
        link = self.proj / ".agentile/coverage/baseline.json"
        link.symlink_to(outside)
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(outside.exists(), "bootstrap wrote through a symlink out of the checkout")
        self.assertNotIn(".agentile/coverage/baseline.json", self._committed())

    def test_a_symlinked_sprint_md_is_never_written_through(self) -> None:
        outside = self.tmp / "outside-sprint.md"
        outside.write_text("status: template\nadopter's file\n")
        sprint = self.proj / self.PLACEHOLDER / "SPRINT.md"
        sprint.unlink()
        sprint.symlink_to(outside)
        _git(self.proj, "add", "-A", "--", self.PLACEHOLDER, env=self.env)
        _git(self.proj, "commit", "-q", "--no-verify", "-m", "symlinked sprint", env=self.env)
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)
        self.assertEqual(outside.read_text(), "status: template\nadopter's file\n",
                         "bootstrap rewrote a file outside the checkout")

    def test_a_symlinked_parent_directory_stops_bootstrap(self) -> None:
        # .agentile/sprints/active committed as a symlink to a directory
        # outside the checkout: nothing outside may be renamed or rewritten.
        active = self.proj / ".agentile/sprints/active"
        outside = self.tmp / "outside-active"
        shutil.copytree(active, outside)
        before = sorted(p.name for p in outside.iterdir())
        sprint_before = (outside / "YYYY-XX-XX-sprint-0-bootstrap/SPRINT.md").read_text()
        _git(self.proj, "rm", "-q", "-r", "--", ".agentile/sprints/active", env=self.env)
        active.symlink_to(outside)
        _git(self.proj, "add", "--", ".agentile/sprints/active", env=self.env)
        _git(self.proj, "commit", "-q", "--no-verify", "-m", "symlinked active", env=self.env)
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0, "bootstrap ran through a symlinked directory")
        self.assertIn("symlink", r.stderr)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), before, "renamed outside the checkout")
        self.assertEqual((outside / "YYYY-XX-XX-sprint-0-bootstrap/SPRINT.md").read_text(), sprint_before)
        self.assertFalse((self.proj / ".agentile/CONFIG.md").exists(), "bootstrap wrote files before refusing")

    def test_an_assume_unchanged_sprint_md_is_not_committed(self) -> None:
        rel = f"{self.PLACEHOLDER}/SPRINT.md"
        _git(self.proj, "update-index", "--assume-unchanged", "--", rel, env=self.env)
        with (self.proj / rel).open("a") as fh:
            fh.write("private notes\n")
        r = self._run_bootstrap()
        self._assert_rename_skipped(r)
        self.assertNotIn("private notes", _git(self.proj, "show", f"HEAD:{rel}", env=self.env))

    def test_a_hard_linked_sprint_md_is_not_rewritten_outside(self) -> None:
        rel = f"{self.PLACEHOLDER}/SPRINT.md"
        outside = self.tmp / "outside-hardlink.md"
        os.link(self.proj / rel, outside)
        before = outside.read_text()
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(outside.read_text(), before, "a hard-linked file outside the checkout was rewritten")

    def test_a_symlinked_index_directory_stops_bootstrap(self) -> None:
        outside = self.tmp / "outside-index"
        outside.mkdir()
        (outside / "INDEX_RAW.tsv").write_text("keep\n")
        index = self.proj / ".agentile/INDEX"
        shutil.rmtree(index)
        index.symlink_to(outside)
        r = self._run_bootstrap()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((outside / "INDEX_RAW.tsv").read_text(), "keep\n", "indexer wrote outside")

    def test_a_dangling_settings_symlink_is_left_alone(self) -> None:
        outside = self.tmp / "outside-settings.json"
        link = self.proj / ".claude/settings.json"
        link.symlink_to(outside)
        r = self._run_bootstrap()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(outside.exists(), "settings were written through a symlink")


class BootstrapRunsEndToEnd(unittest.TestCase):
    """A default run (hooks installed) and a run in a repository with no
    commits yet both reach the bootstrap commit."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ag-boot-e2e-"))
        self.proj = self.tmp / "proj"
        home = self.tmp / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "LC_ALL": "C",
        }
        tracked = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO, check=True, capture_output=True
        ).stdout.decode().split("\0")
        for rel in filter(None, tracked):
            src = REPO / rel
            if not src.is_file():
                continue
            dst = self.proj / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        _git(self.proj, "init", "-q", "-b", "main", env=self.env)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _run(self, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.proj / "bootstrap.sh"), "--non-interactive",
             "--project-name=demo", *extra],
            cwd=self.proj, env=self.env, capture_output=True, text=True,
        )

    def _hooks_dir(self) -> Path:
        hooks = Path(_git(self.proj, "rev-parse", "--git-path", "hooks", env=self.env).strip())
        return hooks if hooks.is_absolute() else self.proj / hooks

    def _head_files(self) -> set:
        return set(_git(self.proj, "show", "--name-only", "--format=", "HEAD",
                        env=self.env).split())

    def test_default_run_installs_hooks_and_commits(self) -> None:
        _git(self.proj, "add", "-A", env=self.env)
        _git(self.proj, "commit", "-q", "-m", "skeleton", env=self.env)
        before = _git(self.proj, "rev-parse", "HEAD", env=self.env).strip()
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("can only be used in a function", r.stderr)
        self.assertIn("Committed.", r.stdout)
        self.assertNotEqual(_git(self.proj, "rev-parse", "HEAD", env=self.env).strip(), before,
                            "no bootstrap commit was made")
        self.assertIn(".agentile/CONFIG.md", self._head_files())
        for name in ("pre-commit", "commit-msg", "post-commit"):
            hook = self._hooks_dir() / name
            self.assertTrue(hook.is_file(), f"{name} hook not installed")
            self.assertIn("agentile-hook-bridge", hook.read_text())
            self.assertTrue(os.access(hook, os.X_OK), f"{name} hook not executable")

    def test_a_rerun_updates_its_own_hooks_and_keeps_a_foreign_one(self) -> None:
        _git(self.proj, "add", "-A", env=self.env)
        _git(self.proj, "commit", "-q", "-m", "skeleton", env=self.env)
        hooks = self._hooks_dir()
        hooks.mkdir(parents=True, exist_ok=True)
        foreign = hooks / "post-commit"
        foreign.write_text("#!/bin/sh\necho mine\n")
        foreign.chmod(0o755)
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(foreign.read_text(), "#!/bin/sh\necho mine\n", "a foreign hook was replaced")
        r2 = self._run()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("Updated pre-commit", r2.stdout)
        self.assertEqual(foreign.read_text(), "#!/bin/sh\necho mine\n")

    def test_a_repository_with_no_commits_is_bootstrapped(self) -> None:
        r = self._run("--no-hooks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Committed.", r.stdout)
        files = self._head_files()
        for rel in (".agentile/CONFIG.md", ".agentile/coverage/BASELINE.md",
                    ".agentile/coverage/baseline.json", "CLAUDE.md"):
            self.assertIn(rel, files)
        import json
        baseline = json.loads((self.proj / ".agentile/coverage/baseline.json").read_text())
        self.assertEqual(baseline["day_zero_commit"], "unknown")
        md = (self.proj / ".agentile/coverage/BASELINE.md").read_text()
        self.assertNotIn("<full git hash>", md)
        self.assertNotIn("HEAD\nunknown", md)

    def test_a_repository_with_no_commits_and_default_hooks(self) -> None:
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(".agentile/CONFIG.md", self._head_files())
        self.assertTrue((self._hooks_dir() / "pre-commit").is_file())


if __name__ == "__main__":
    unittest.main()

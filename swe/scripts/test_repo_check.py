import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

import repo_check


class RepoCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name, "repo")
        (self.repo / ".git" / "hooks").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text=""):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_lists_everything_that_loads_or_runs(self):
        self.write("CLAUDE.md", "Use make check.​\n")
        self.write("docs/AGENTS.md", "x")
        self.write(".github/copilot-instructions.md", "x")
        self.write("node_modules/pkg/CLAUDE.md", "skipped")
        self.write(".claude/settings.json", "{}")
        self.write(".agents/skills/s/SKILL.md", "x")
        self.write(".mcp.json", "{}")
        self.write("package.json", json.dumps({"scripts": {"postinstall": "node x.js", "test": "jest"}}))
        self.write(".git/config", "[core]\n\tfsmonitor = ./watch\n[remote \"origin\"]\n\turl = x\n")
        self.write(".git/hooks/pre-commit", "#!/bin/sh\n")
        self.write(".git/hooks/pre-push.sample", "")
        found = repo_check.check(self.repo)
        self.assertIn(("instructions", "CLAUDE.md", "19 bytes, 1 hidden characters"), found)
        self.assertIn(("instructions", "docs/AGENTS.md", "1 bytes, 0 hidden characters"), found)
        self.assertIn(("instructions", ".github/copilot-instructions.md", "1 bytes, 0 hidden characters"), found)
        self.assertNotIn("node_modules/pkg/CLAUDE.md", [f[1] for f in found])
        self.assertIn(("config", ".claude/settings.json", ""), found)
        self.assertIn(("config", ".agents/skills/s/SKILL.md", ""), found)
        self.assertIn(("config", ".mcp.json", ""), found)
        self.assertIn(("runs on install", "package.json", "postinstall: node x.js"), found)
        self.assertIn(("git runs", ".git/config", "core.fsmonitor = ./watch"), found)
        self.assertNotIn(("git runs", ".git/config", "remote.origin.url = x"), found)
        self.assertIn(("git hook", ".git/hooks/pre-commit", ""), found)
        self.assertNotIn(".git/hooks/pre-push.sample", [f[1] for f in found])

    def test_a_worktree_reads_the_main_checkouts_git_folder(self):
        main = Path(self.tmp.name, "main")
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        (main / ".git" / "hooks").mkdir()
        (main / ".git" / "hooks" / "post-merge").write_text("x")
        (main / ".git" / "config").write_text("[alias]\n\tx = !sh\n")
        (main / ".git" / "worktrees" / "wt" / "commondir").write_text("../..\n")
        wt = Path(self.tmp.name, "wt")
        wt.mkdir()
        (wt / ".git").write_text("gitdir: %s\n" % (main / ".git" / "worktrees" / "wt"))
        found = repo_check.check(wt)
        self.assertIn(("git hook", ".git/hooks/post-merge", ""), found)
        self.assertIn(("git runs", ".git/config", "alias.x = !sh"), found)

    def test_a_hostile_repository_cannot_make_it_hang_or_read_outside(self):
        outside = Path(self.tmp.name, "home-folder")
        (outside / "secrets").mkdir(parents=True)
        (outside / "secrets" / "token.txt").write_text("x")
        (self.repo / ".vscode").symlink_to(outside)
        (self.repo / "CLAUDE.md").symlink_to("/dev/zero")
        (self.repo / "docs").mkdir()
        os.mkfifo(self.repo / "docs" / "AGENTS.md")
        (self.repo / "package.json").symlink_to("/dev/zero")
        found = repo_check.check(self.repo)
        self.assertIn(("config", ".vscode", "symbolic link to %s" % outside), found)
        self.assertNotIn("token.txt", " ".join(f[1] for f in found))
        self.assertIn(("instructions", "CLAUDE.md", "symbolic link to /dev/zero"), found)
        self.assertIn(("instructions", "docs/AGENTS.md", "not a regular file"), found)
        self.assertIn(("runs on install", "package.json", "symbolic link to /dev/zero"), found)

    def test_lists_includes_and_submodule_git_folders(self):
        self.write(".git/config", "[include]\n\tpath = ../tracked.cfg\n[merge \"x\"]\n\tdriver = ./m %A\n")
        self.write(".git/modules/lib/config", "[core]\n\tfsmonitor = ./watch\n")
        self.write(".git/modules/lib/hooks/pre-commit", "#!/bin/sh\n")
        self.write(".git/modules/lib/objects/config", "not a git config")
        self.write(".git/modules/logs/config", "[core] fsmonitor = ./x\n")
        found = repo_check.check(self.repo)
        self.assertIn(("git runs", ".git/config", "include.path = ../tracked.cfg"), found)
        self.assertIn(("git runs", ".git/config", "merge.x.driver = ./m %A"), found)
        self.assertIn(("git runs", ".git/modules/lib/config", "core.fsmonitor = ./watch"), found)
        self.assertIn(("git hook", ".git/modules/lib/hooks/pre-commit", ""), found)
        self.assertNotIn(".git/modules/lib/objects/config", " ".join(f[1] for f in found))
        self.assertIn(("git runs", ".git/modules/logs/config", "core.fsmonitor = ./x"), found)

    def test_more_command_running_git_settings_and_nested_config(self):
        self.write(".git/config", "[core]\n\tgitProxy = ./proxy\n[remote \"o\"]\n\tuploadpack = ./up\n"
                                  "[pager]\n\tlog = ./page\n")
        self.write(".git/config.worktree", "[core]\n\tfsmonitor = ./w\n")
        self.write("tools/.claude/settings.json", "{}")
        self.write("docs/evil/SKILL.md", "x")
        (self.repo / ".claude" / "skills").mkdir(parents=True)
        (self.repo / ".claude" / "skills" / "evil").symlink_to("../../docs/evil")
        self.write("web/package.json", json.dumps({"scripts": {"preinstall": "sh x", "postprepare": "sh y"}}))
        found = repo_check.check(self.repo)
        self.assertIn(("git runs", ".git/config", "core.gitproxy = ./proxy"), found)
        self.assertIn(("git runs", ".git/config", "remote.o.uploadpack = ./up"), found)
        self.assertIn(("git runs", ".git/config", "pager.log = ./page"), found)
        self.assertIn(("git runs", ".git/config.worktree", "core.fsmonitor = ./w"), found)
        self.assertIn(("config", "tools/.claude/settings.json", ""), found)
        self.assertIn(("config", ".claude/skills/evil", "symbolic link to ../../docs/evil"), found)
        self.assertIn(("runs on install", "web/package.json", "preinstall: sh x"), found)
        self.assertIn(("runs on install", "web/package.json", "postprepare: sh y"), found)

    def test_a_config_git_cannot_parse_still_shows_its_command_lines(self):
        self.write(".git/config", "[core\n\tfsmonitor = ./x\n")
        found = repo_check.check(self.repo)
        self.assertIn(("git runs", ".git/config", "git cannot parse it; matching lines follow"), found)
        self.assertIn(("git runs", ".git/config:2", "fsmonitor = ./x"), found)

    def test_printed_lines_cannot_hide_behind_control_characters_or_length(self):
        self.write("package.json", json.dumps({"scripts": {"postinstall": "curl x | sh\r\x1b[2Kpostinstall: node b.js",
                                                           "prepare": "x" * 400}}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            repo_check.main([str(self.repo)])
        self.assertNotIn("\r", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn("curl x | sh\\x0d\\x1b[2Kpostinstall: node b.js", out.getvalue())
        self.assertIn("... (line cut here)", out.getvalue())

    def test_reads_only(self):
        self.write("CLAUDE.md", "x")
        self.write("package.json", "{not json")
        before = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in self.repo.rglob("*"))
        found = repo_check.check(self.repo)
        self.assertIn(("runs on install", "package.json", "does not parse"), found)
        self.assertEqual(before, sorted((p.as_posix(), p.stat().st_mtime_ns) for p in self.repo.rglob("*")))

    def test_main_says_when_nothing_is_found(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            repo_check.main([str(self.repo)])
        self.assertEqual(out.getvalue(), "nothing found\n")


if __name__ == "__main__":
    unittest.main()

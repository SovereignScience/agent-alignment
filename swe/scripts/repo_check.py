#!/usr/bin/env python3
"""List what an agent, editor or tool would load or run in a repository, without running any of it.

It follows no symbolic link, reads only regular files, at most READ_LIMIT bytes of each, and escapes
anything unprintable in what it prints, so a repository it does not trust cannot make it hang or hide a
line behind terminal control characters. It reads nothing outside the checkout: a .git file, commondir
or core.hooksPath that points elsewhere is reported with its real path and left unread, unless the owner
passes --follow-outside. Paths outside the checkout are always shown in full. It lists the hooks in
.git/hooks and in every folder a core.hooksPath in the checkout's git config names, and leaves which
one git uses to the reader.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import unicodedata

INSTRUCTION_FILES = {"AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md",
                     ".cursorrules", ".windsurfrules", "copilot-instructions.md"}
CONFIG_FILES = {".mcp.json", ".envrc", ".pre-commit-config.yaml", ".gitmodules", ".tool-versions"}
CONFIG_DIRS = {".claude", ".codex", ".agents", ".cursor", ".vscode", ".devcontainer", ".gemini", ".husky",
               ".githooks"}
INSTALL_SCRIPTS = ("preinstall", "install", "postinstall", "preprepare", "prepare", "postprepare", "prepublish")
SKIP = {".git", "node_modules", ".venv", "venv", ".worktrees"}
GIT_DATA = {"objects", "refs", "logs", "hooks", "info"}
# Git settings whose value is a command or names a file of more settings.
RUN_KEYS = {"fsmonitor", "hookspath", "sshcommand", "gitproxy", "pager", "editor", "askpass", "external",
            "textconv", "clean", "smudge", "process", "command", "helper", "program", "driver", "cmd",
            "uploadpack", "receivepack", "alternaterefscommand", "defaultkeycommand", "update", "difffilter"}
RUN_SECTIONS = {"filter", "alias", "credential", "include", "includeif", "pager"}
# The fallback for a file git will not parse: a key at the start of a line or after a section header.
GIT_RUNS = re.compile(r"^\s*(\[[^\]]*\]\s*)?(%s)\s*=|^\s*\[(%s)\b" % ("|".join(sorted(RUN_KEYS)),
                                                                    "|".join(sorted(RUN_SECTIONS))), re.I)
READ_LIMIT = 2 * 1024 * 1024
WIDTH = 240


def hidden(text):
    return sum(1 for ch in text if unicodedata.category(ch) in ("Cf", "Co") or 0xE0000 <= ord(ch) <= 0xE007F)


def shown(text):
    return "".join(c if c.isprintable() else ("\\x%02x" % ord(c) if ord(c) < 256 else "\\u%04x" % ord(c))
                   for c in text)


def kind_of(path):
    """None for a regular file, else what it is instead."""
    try:
        mode = os.lstat(path).st_mode
    except OSError as error:
        return "unreadable (%s)" % error.strerror
    if stat.S_ISLNK(mode):
        return "symbolic link to " + os.readlink(path)
    return None if stat.S_ISREG(mode) else "not a regular file"


def load(path):
    """(at most READ_LIMIT + 1 bytes, None) for a regular file, else (None, what is there instead). The checks
    apply to the file it opened, so it never reads through a symbolic link or waits on a pipe."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        return None, kind_of(path) or "unreadable (%s)" % error.strerror
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None, "not a regular file"
    with os.fdopen(fd, "rb") as handle:
        return handle.read(READ_LIMIT + 1), None


def text(data):
    return data[:READ_LIMIT].decode(errors="replace")


class Scan:
    def __init__(self, repo, follow_outside=False):
        self.repo = Path(repo)
        self.root = os.path.realpath(repo)
        self.follow = follow_outside
        self.found = []

    def inside(self, path):
        real = os.path.realpath(path)
        return real == self.root or real.startswith(self.root + os.sep)

    def label(self, path):
        """path by its own name in its folder's real path, relative when inside the checkout."""
        named = Path(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        return os.path.relpath(named, self.root) if self.inside(named.parent) else str(named)

    def allowed(self, path, what):
        """True if path may be read; otherwise report it, with its real path, and return False."""
        if self.inside(path) or self.follow:
            return True
        self.found.append(("outside", what, "points to %s; not read (pass --follow-outside to read it)"
                           % os.path.realpath(path)))
        return False

    def git_dirs(self):
        """(own, common): the git folder with this checkout's own files, and the shared one git takes config
        and hooks from, None when it was not read."""
        git = self.repo / ".git"
        if git.is_symlink():
            self.found.append(("git runs", ".git", kind_of(git)))
            return None, None
        if git.is_dir():
            own = git
        elif git.is_file():
            data, other = load(git)
            match = re.match(r"gitdir:\s*(.+)", text(data).strip()) if data is not None else None
            if not match or "\0" in match.group(1):
                self.found.append(("git runs", ".git", other or "a .git file with no usable gitdir line"))
                return None, None
            own = Path(os.path.realpath(self.repo / match.group(1)))
            if not own.is_dir() or not self.allowed(own, ".git gitdir"):
                return None, None
        else:
            return None, None
        pointer = own / "commondir"
        if not os.path.lexists(pointer):
            return own, own
        where = "commondir in " + self.label(own)
        data, other = load(pointer)
        if not other and "\0" in text(data):
            other = "holds a NUL byte"
        if other:
            self.found.append(("git runs", where, other + "; not read"))
            return own, None
        common = Path(os.path.realpath(own / text(data).strip()))
        if not self.allowed(common, where) or not common.is_dir():
            return own, None
        return own, common

    def config_settings(self, data):
        """The settings git reads from data, with includes off, or None when git cannot parse them."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with tempfile.NamedTemporaryFile(prefix="repo_check-", suffix=".cfg") as copy:
            copy.write(data)
            copy.flush()
            run = subprocess.run(["git", "config", "--file", copy.name, "--no-includes", "--list", "--null"],
                                 capture_output=True, env=dict(env, GIT_CONFIG_NOSYSTEM="1", HOME="/nonexistent"),
                                 timeout=10)
        if run.returncode != 0:
            return None
        pairs = []
        for item in run.stdout.decode(errors="replace").split("\0"):
            if item:
                key, _, value = item.partition("\n")
                pairs.append((key, value))
        return pairs

    def config(self, path):
        """Report path's command-running settings and return its settings: [] for no file, None when it
        was not read or git cannot parse it."""
        if not os.path.lexists(path):
            return []
        where = self.label(path)
        data, other = load(path)
        if other:
            self.found.append(("git runs", where, other + "; not read"))
            return None
        notes = ["only its first %d bytes were read" % READ_LIMIT] if len(data) > READ_LIMIT else []
        data = data[:READ_LIMIT]
        pairs = self.config_settings(data)
        if pairs is None:
            notes.append("git cannot parse it; matching lines follow")
        if notes:
            self.found.append(("git runs", where, "; ".join(notes)))
        if pairs is None:
            self.found += [("git runs", "%s:%d" % (where, n), line.strip())
                           for n, line in enumerate(text(data).splitlines(), 1) if GIT_RUNS.search(line)]
            return None
        for key, value in pairs:
            parts = key.lower().split(".")
            if parts[-1] in RUN_KEYS or parts[0] in RUN_SECTIONS:
                self.found.append(("git runs", where, "%s = %s" % (key, value)))
        return pairs

    def hooks(self, folder, kind="git hook"):
        if folder.is_symlink():
            self.found.append((kind, self.label(folder), kind_of(folder)))
        elif folder.is_dir():
            self.found += [(kind, self.label(h), kind_of(h) or "") for h in sorted(folder.iterdir())
                           if not h.name.endswith(".sample") and not h.is_dir()]

    def git(self):
        own, common = self.git_dirs()
        if own is None:
            return
        main = common or own
        folders = [main / "hooks"]
        for path in (main / "config", own / "config.worktree"):
            for key, value in self.config(path) or ():
                if key.lower() == "core.hookspath" and value:
                    folder = Path(os.path.expanduser(value))
                    folders.append(folder if folder.is_absolute() else self.repo / folder)
        for folder in dict.fromkeys(folders):
            if self.allowed(folder, "core.hooksPath"):
                self.hooks(folder)
        for sub in ("modules", "worktrees"):
            top = main / sub
            if top.is_dir() and not top.is_symlink():
                for folder, dirs, files in os.walk(top):
                    is_git = "config" in files or "config.worktree" in files
                    dirs[:] = sorted(d for d in dirs if not (is_git and d in GIT_DATA))
                    if is_git:
                        self.config(Path(folder) / "config")
                        self.config(Path(folder) / "config.worktree")
                        self.hooks(Path(folder) / "hooks")

    def tree(self):
        repo = self.repo
        for folder, dirs, files in os.walk(repo):
            here = Path(folder)
            in_config = any(part in CONFIG_DIRS for part in here.relative_to(repo).parts)
            for d in sorted(dirs):
                if (here / d).is_symlink():
                    self.found.append(("config" if in_config or d in CONFIG_DIRS else "symlink",
                                       (here / d).relative_to(repo).as_posix(), kind_of(here / d)))
            dirs[:] = sorted(d for d in dirs if d not in SKIP and not (here / d).is_symlink())
            for name in sorted(files):
                path = here / name
                rel = path.relative_to(repo).as_posix()
                if name in INSTRUCTION_FILES:
                    data, other = load(path)
                    self.found.append(("instructions", rel, other or "%d bytes, %d hidden characters" % (
                        path.stat().st_size, hidden(text(data)))))
                elif in_config or name in CONFIG_FILES:
                    self.found.append(("config", rel, kind_of(path) or ""))
                if name == "package.json":
                    self.install_scripts(path, rel)

    def install_scripts(self, path, rel):
        data, other = load(path)
        if other:
            self.found.append(("runs on install", rel, other))
            return
        try:
            scripts = json.loads(text(data)).get("scripts", {})
        except (ValueError, AttributeError, RecursionError):
            self.found.append(("runs on install", rel, "does not parse"))
            return
        self.found += [("runs on install", rel, "%s: %s" % (k, scripts[k])) for k in INSTALL_SCRIPTS
                       if isinstance(scripts, dict) and k in scripts]


def check(repo, follow_outside=False):
    scan = Scan(repo, follow_outside)
    for step in (scan.tree, scan.git):
        # A path the repository chose can still be unusable, such as a name too long for the system; say so
        # and keep what was found, so a hostile repository cannot hide the list by breaking the scan.
        try:
            step()
        except (OSError, ValueError, RecursionError) as error:
            scan.found.append(("scan stopped", step.__name__, "%s: %s" % (type(error).__name__, error)))
    return list(dict.fromkeys(scan.found))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", nargs="?", default=".", help="the repository's folder (default: this folder)")
    parser.add_argument("--follow-outside", action="store_true",
                        help="also read git folders and hook folders outside the checkout, such as a worktree's")
    args = parser.parse_args(argv)
    if not Path(args.repo).is_dir():
        parser.error("no folder at " + args.repo)
    found = check(args.repo, args.follow_outside)
    for kind, path, detail in found:
        line = ("%-16s %s  %s" % (kind, shown(path), shown(detail))).rstrip()
        print(line if len(line) <= WIDTH else line[:WIDTH - 22] + " ... (line cut here)")
    if not found:
        print("nothing found")


if __name__ == "__main__":
    main()

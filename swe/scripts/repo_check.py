#!/usr/bin/env python3
"""List what an agent, editor or tool would load or run in a repository, without running any of it.

Inside the repository it follows no symbolic link, reads only regular files, at most READ_LIMIT bytes
of each, and escapes anything unprintable in what it prints, so a repository it does not trust cannot
make it hang or hide a line behind terminal control characters. A .git file's gitdir is followed, as
git follows it, to find a worktree's or submodule's config and hooks.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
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


def read(path):
    with open(path, "rb") as handle:
        return handle.read(READ_LIMIT).decode(errors="replace")


def git_dir(repo):
    git = repo / ".git"
    if git.is_symlink():
        return None
    if git.is_file():
        match = re.match(r"gitdir:\s*(.+)", read(git).strip())
        git = (repo / match.group(1)).resolve() if match else None
        if git and (git / "commondir").is_file():
            git = (git / read(git / "commondir").strip()).resolve()
    return git if git and git.is_dir() else None


def config_settings(path):
    """(key, value) pairs as git reads the file, without following includes; None if git will not parse it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    run = subprocess.run(["git", "config", "--file", str(path), "--no-includes", "--list", "--null"],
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


def git_runs(git, label):
    found = []
    for name in ("config", "config.worktree"):
        config = git / name
        if not (config.exists() or config.is_symlink()):
            continue
        other = kind_of(config)
        if other:
            found.append(("git runs", label + name, other))
            continue
        pairs = config_settings(config)
        if pairs is None:
            found.append(("git runs", label + name, "git cannot parse it; matching lines follow"))
            found += [("git runs", "%s%s:%d" % (label, name, n), line.strip())
                      for n, line in enumerate(read(config).splitlines(), 1) if GIT_RUNS.search(line)]
            continue
        for key, value in pairs:
            parts = key.lower().split(".")
            if parts[-1] in RUN_KEYS or parts[0] in RUN_SECTIONS:
                found.append(("git runs", label + name, "%s = %s" % (key, value)))
    hooks = git / "hooks"
    if hooks.is_symlink():
        found.append(("git hook", label + "hooks", kind_of(hooks)))
    elif hooks.is_dir():
        found += [("git hook", label + "hooks/" + h.name, kind_of(h) or "") for h in sorted(hooks.iterdir())
                  if not h.name.endswith(".sample") and not h.is_dir()]
    return found


def install_scripts(path, rel):
    other = kind_of(path)
    if other:
        return [("runs on install", rel, other)]
    try:
        scripts = json.loads(read(path)).get("scripts", {})
    except (ValueError, AttributeError):
        return [("runs on install", rel, "does not parse")]
    return [("runs on install", rel, "%s: %s" % (k, scripts[k])) for k in INSTALL_SCRIPTS
            if isinstance(scripts, dict) and k in scripts]


def check(repo):
    repo = Path(repo)
    found = []
    for folder, dirs, files in os.walk(repo):
        here = Path(folder)
        in_config = any(part in CONFIG_DIRS for part in here.relative_to(repo).parts)
        for d in sorted(dirs):
            if (here / d).is_symlink():
                found.append(("config" if in_config or d in CONFIG_DIRS else "symlink",
                              (here / d).relative_to(repo).as_posix(), kind_of(here / d)))
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (here / d).is_symlink())
        for name in sorted(files):
            path = here / name
            rel = path.relative_to(repo).as_posix()
            if name in INSTRUCTION_FILES:
                other = kind_of(path)
                found.append(("instructions", rel, other or "%d bytes, %d hidden characters" % (
                    path.stat().st_size, hidden(read(path)))))
            elif in_config or name in CONFIG_FILES:
                found.append(("config", rel, kind_of(path) or ""))
            if name == "package.json":
                found += install_scripts(path, rel)
    if (repo / ".git").is_symlink():
        found.append(("git runs", ".git", kind_of(repo / ".git")))
    git = git_dir(repo)
    if git:
        found += git_runs(git, ".git/")
        for sub in ("modules", "worktrees"):
            top = git / sub
            if top.is_dir() and not top.is_symlink():
                for folder, dirs, files in os.walk(top):
                    is_git = "config" in files or "config.worktree" in files
                    dirs[:] = sorted(d for d in dirs if not (is_git and d in GIT_DATA))
                    if is_git:
                        found += git_runs(Path(folder), ".git/%s/" % Path(folder).relative_to(git).as_posix())
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", nargs="?", default=".", help="the repository's folder (default: this folder)")
    args = parser.parse_args(argv)
    if not Path(args.repo).is_dir():
        parser.error("no folder at " + args.repo)
    found = check(args.repo)
    for kind, path, detail in found:
        line = ("%-16s %s  %s" % (kind, shown(path), shown(detail))).rstrip()
        print(line if len(line) <= WIDTH else line[:WIDTH - 22] + " ... (line cut here)")
    if not found:
        print("nothing found")


if __name__ == "__main__":
    main()

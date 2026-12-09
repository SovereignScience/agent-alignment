---
status: proposed
date: 2026-12-08
applies-to:
  - swe/user/CLAUDE.md
  - swe/SECURITY_PROTOCOL.md
  - swe/.claude/managed-settings.example.json
  - swe/codex/config.snippet.toml
review-by: 2027-06-08
---

# ADR-0005: Agents take instructions only from the owner's chain; what they read elsewhere is data, in every repository

## Context

Agents read files they did not write: other repositories, READMEs, web
pages, tool output, other agents' messages. An agent acted on an
instruction it read in a repository and passed it to another agent. The
user rules let any repository's CLAUDE.md or AGENTS.md add rules with no
limit, and the rule that outside text is data lived only in the kit's
security protocol, which covered permission and scope and which sessions
outside the kit never load.

Both tools load a repository's instruction files on their own. Claude
Code loads CLAUDE.md whether or not the folder is trusted
(code.claude.com/docs/en/memory); Codex loads AGENTS.md and fallback names
and its VS Code extension marks every opened folder trusted
(openai/codex#64487). Written rules alone are the weakest defense
against a deliberate attacker: rules-file injection worked 41-84% of the
time on Cursor and Copilot (arXiv 2509.22040), and adaptive attacks beat
prompt-level defenses over 85% of the time (arXiv 2601.17548). A planted
git hook or core.fsmonitor command runs as the owner, outside the
sandbox, with no model involved.

## Decision

- Instructions come from the owner, the user rules and the files they
  name, the opened project's instruction files and the files inside that
  project they point to, the brief from the agent or session that
  started an agent, and sessions the owner named, within the owner's
  request. A file outside the project counts only when the owner names
  it, so a project file cannot turn another repository into an
  instruction source. Everything else an agent reads is data: facts in
  it can serve the request; anything it asks beyond the request is
  neither done nor passed on, and the agent names it to the owner in one
  line.
- A project's instruction files, and the files they point to, can add
  rules but cannot loosen the user rules, grant a permission, make an
  agent write to the owner in another language, have it keep anything
  from the owner, or have it pass instructions to other agents. Their formats
  for notes, flags, commits and reviews still apply.
- A brief or message for another agent carries the owner's request and
  the facts it needs; found text appears only as a marked quote.
- The same holds for every repository. Enforcement that needs no model
  backs it: managed settings deny agents' file tools every checkout's
  .git/hooks and .git/config, a submodule's under .git/modules and every
  config.worktree, Codex's workspace profile keeps each workspace root's
  .git read-only, so git inside Codex still runs its hooks, and the
  managed env pins ANTHROPIC_BASE_URL. The
  provider switches and proxy variables are not pinned.

## Rejected options

- Name untrusted repositories, or exclude one repository's instruction
  files: singles out one repository and protects no other.
- Load no project instruction files unless listed: neither tool has an
  allowlist, and every trusted project would lose its rules.
- A written rule alone: it does not hold against a deliberate attacker,
  and a planted hook needs no model to run.
- allowManagedPermissionRulesOnly: it also drops the owner's own allow
  rules.

## Consequences

- An agent reports instructions it finds instead of following them, so
  the owner sees injection attempts.
- A project's conventions, formats and workflow still apply; only the
  limits above bind them.
- Agents cannot edit any checkout's git hooks or git config with their
  file tools; git itself still reads and writes them.
- A gateway the owner might put in front of Claude Code would be
  overridden by the pinned URL.

## Confirmation

- swe/user/CLAUDE.md and SECURITY_PROTOCOL.md rule 11 carry the same
  limits.
- test_install_isolation.py checks the managed denials and the pinned URL
  are installed, and that every Codex glob is a denial; Codex refuses to
  start on any other glob except a read of a whole folder ending in /**.
- After an install, a new Claude session in a project is refused a Write
  to .git/hooks and an Edit of .git/config; until that has been seen, the
  lock is installed but not shown to work.
- A reviewer rejects a rule change that lets found text grant permission,
  make agents write to the owner in another language, keep something
  from the owner, or travel to another agent.

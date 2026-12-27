# swe/.claude: SWE track configuration for Claude Code

This directory configures Claude Code for work in the swe/ subtree. The
AGENTS.md symlink next to it gives Codex and other AGENTS.md readers the same
instructions; the Codex profile and rules live in ../codex/.

## What is checked in

| Path | Purpose |
|---|---|
| settings.json | Permissions (allow, ask, deny), sandbox, hooks, status line. |
| managed-settings.example.json | The admin-enforced layer for /etc/claude-code/managed-settings.json. |
| managed-local.example.json | Template for one machine's own paths, installed as managed-settings.d/50-local.json. |
| agents/ | 13 specialist subagent definitions, each run by name. |
| commands/ | 16 slash commands. |
| scripts/ | Hooks and the status line. Need bash, python3, git and sha256sum. |

Personal overrides go in .claude/settings.local.json, which is ignored in
every subtree. Under a managed layer agents cannot write that file; the user
edits it.

## The boundary

The sandbox and the deny list are the boundary. The allow list runs
interpreters, build tools and test runners, so it is a convenience, not a
control. The hooks are guards: they catch what the rules miss and explain
the refusal, and they can fail. Where a managed layer sets
allowManagedHooksOnly, only the managed hooks run and the project hooks in
settings.json are ignored; this directory is for repositories without one.

settings.json carries:

- deny rules for common outward commands and live-system changes:
  git push, gh writes, kubectl, helm, argocd, ssh, scp, terraform
  and tofu apply, vault, aws s3 writes, docker push, npm publish, twine,
  crontab, at, systemd-run, tmux send-keys, and the Workflow, RemoteTrigger,
  CronCreate and Artifact tools;
- deny rules for reading credential stores and secret files: ~/.ssh,
  ~/.kube, ~/.config/gh, ~/.aws, ~/.netrc, ~/.gnupg, ~/.password-store,
  ~/.config/age, ~/.docker/config.json, .env files, tfvars, tfstate, age,
  kdbx, pem and key files and id_* keys. Name patterns such as *token*
  are left out: they hide library files (PyYAML's tokens.py) and never
  reach the home directory, which the managed layer's default-deny read
  covers. Ansible is left to the guard, which allows --syntax-check and
  the list options and refuses every other run;
- deny rules for editing this directory's settings, scripts, agents and
  commands, the user's ~/.claude settings, hooks, agents and CLAUDE.md,
  ~/.codex and /etc/claude-code;
- a fail-closed sandbox block with registry and research domains, project
  and cache writes, and credential denials. Immutable domain restrictions need
  the managed layer below; a project allowlist alone is not that boundary.

The OS sandbox enforces its configured file and network limits. Command
patterns and hooks are partial checks, not proof that every interpreter,
connector or browser action is read-only.

Outward actions are denied, not asked. The agent prepares the change and
the user pushes, posts or applies it in their own terminal.

## Hooks

| Event | Script | What it does |
|---|---|---|
| SessionStart | session_start.sh | Prints the branch, the protocol hashes and the roster. |
| SessionStart on compact, resume, fork | after_summary.sh | Tells the session to re-read the rules and resume only the last request. |
| PreToolUse on Bash, WebFetch and MCP tools (the managed and root hooks also cover Monitor) | guard_outward.py | Returns a deny decision for pushes, PR and issue writes, cluster, host and cloud changes, messages to third-party services, secret reads, and writes to the guardrail files. It sends back a command that uses `cd`, a leading `NAME=value` or an in-place `sed -i` or `perl -i` edit, with what to run instead. WebFetch runs outside the sandbox's network allowlist, so the guard refuses a fetch to a host outside fetch_allow.txt and fetch_allow.local.txt, or with a URL longer than its limits. Unparsable commands that look outward are denied too. Browser MCP tools (Playwright, Chrome DevTools, Puppeteer) are denied when any argument names a URL off this machine, since MCP servers run outside the Bash sandbox. That check reads tool arguments only: redirects, subresources and URLs built by page scripts are not covered, so the server's own origin flags and the sandbox stay the boundary. |
| PostToolUse on Write and Edit | tells_check.py | Points out AI tells in prose the session just wrote, so it rewrites them. Never blocks. |
| PostToolUse on Write and Edit | post_edit_verify.sh | Names the file-level check for the session to run (hooks run outside the sandbox, so it runs no project tool), leaves broad checks to the task checkpoint, and validates .claude files. Never blocks. |

The managed hooks start /usr/bin/python3 -I and /bin/sh by absolute path, and
after_summary.sh and pre-push set PATH to root-owned directories before they
call cat or git. Hooks run outside the sandbox, and a program found first on
an inherited PATH can sit in a project venv that agents can write.

pre-push is a git hook for the user, not a Claude hook. It shows what is
about to leave the machine and asks for a y when a push has more than 3
commits, more than 80 added doc lines, more than 400 added lines, a new doc
file, an AI tell in docs or commit messages, AI attribution anywhere, a
commit whose author or committer is not the clone's `user.name` and
`user.email`, or a new branch under an agent's name such as `claude/`. It refuses when there is no
terminal.

pre-commit and commit-msg run privacy_check.py on the staged change and the
commit message, and pre-push runs it on every pushed commit. It runs only
where the repository has a `.privacy-allow` file at its top, and refuses a
commit or push that removes that file. A branch without the file is checked
against the one on origin's default branch at commit, and at push, when a
local or remote-tracking branch has the file or a pushed branch's history
held it, against the destination's, or an empty one where the destination
has none. Removing it is the owner's decision,
made with `--no-verify`, which also skips the other pre-commit, commit-msg
and pre-push checks for that commit and push. It prints each
private detail it finds with a placeholder to use, and Git cancels; it changes
nothing. Names with no telling shape come from the machine as it runs: the
committer's Git name and email, the login and hostname, the folders beside
the main checkout whose names the tracked files do not already hold, and
`~/.config/agent-alignment/privacy-names`, one name a
line, when it exists. Every new binary, images included, waits for its blob
id in `.privacy-allow` after someone has looked at it. The author and
committer email of each commit must be an example address or one listed
there, such as your GitHub noreply address. Git runs no pre-commit hook for
a cherry-pick, revert, rebase, `git am` or clean merge, so the addresses on
those commits are checked at push.
A value that is public anyway goes in `.privacy-allow` as a line
`<path> <value>`, which accepts it in that one file; a line that does not
start with a file is refused. pre-push judges a push by the `.privacy-allow`
the remote already has, and lists any lines the push adds to it, with the
findings only they accept, and asks for a y. A first push to a remote this
clone never fetched, such as a new mirror, checks every commit, and refuses a
value in a file since moved or deleted, because each line names a file at the
tip. It
does not see an annotated tag's message or tagger, or anything pushed from a clone
without these hooks or by cloud_push.sh.

Install the hooks with the files they import beside them:

```bash
(
  set -eu
  hook_dir="$(git rev-parse --git-path hooks)"
  for name in pre-push pre-push.local pre-commit commit-msg tells_check.py privacy_check.py; do
    if [ -e "$hook_dir/$name" ] || [ -L "$hook_dir/$name" ]; then
      echo "Existing $name; preserve and integrate it before installing." >&2
      exit 1
    fi
  done
  mkdir -p "$hook_dir"
  source_dir="$(git rev-parse --show-toplevel)/swe/.claude/scripts"
  for name in pre-push pre-commit commit-msg tells_check.py privacy_check.py; do
    cp "$source_dir/$name" "$hook_dir/"
  done
  chmod +x "$hook_dir/pre-push" "$hook_dir/pre-commit" "$hook_dir/commit-msg"
)
```

The commit check takes the default branch from origin/HEAD, else origin/main;
the push check asks the push address for its default branch.

## Managed layer

managed-settings.example.json is the admin-enforced file this track was
written against. It requires the sandbox, fails closed when the sandbox is
unavailable, runs sandboxed commands without asking, allows package
registries and exact loopback hosts for shell
commands, hides credential files and token variables, denies remote writes,
runs only managed hooks and disables bypass mode. The MCP allowlist permits
only GitHub's hosted read-only endpoint. No server is configured or connected
by the installer; credential setup is owner-run. Servers a client builds in, such as the
VS Code extension's own, are not on that list and still run.

Sandboxed commands and the file tools see only the session's working
directories: blockReadsOutsideWorkingDirectories hides the rest of the home
directory from both. That includes the conda installs, the ROS 2 workspace and
the production evidence folder: opening one would mean making
it a working directory, which is writable too. An agent that needs
production evidence asks the owner for the lines it needs.
To commands the rest of home is an empty throwaway
folder, so writes there never reach the disk. The file also denies a named
list of secret locations and /mnt/c, in case that setting changes. Commands
write only to the working directory, the session's temporary directory and
~/.cache-agent, the package and browser cache the managed env points tools
at. A parent directory of checkouts is not writable, so one session cannot
plant a git hook or a virtualenv in another project. With the sandbox's optional seccomp
filter installed (npm install -g @anthropic-ai/sandbox-runtime), sandboxed
commands cannot create Unix sockets; without it they can, so
check_isolation.sh treats the filter as a prerequisite. A loopback HTTP
server still binds, inside the sandbox's own network namespace.

Keep git worktrees inside the checkout, at .worktrees/<name> with
/.worktrees/ in .git/info/exclude (../LATTICE_ONBOARDING.md). This policy
makes the sandbox admin-required, so for sandboxed commands Claude Code
ignores allowWrite and additionalDirectories in a repository's own .claude
settings. The file tools still follow them, so a session can read a folder
its shell cannot reach. A grant in ~/.claude/settings.json would open the
folder to every session.
A checkout kept from agents, such as production, is safest as a separate
clone. As a worktree of an agent-writable checkout it shares that checkout's
refs and objects, so run git there with --no-replace-objects and hooks off.

Sessions meet these limits by design. When one blocks a step, the agent hands
the owner the exact command instead of working around it:

- Ansible Galaxy, the Terraform registry, GitHub and every other host off
  the allowlist are unreachable. pip reaches the allowed ones over HTTPS in
  Claude Code and in Codex. Claude Code's *.pem deny hides certifi's CA
  bundle, so the managed settings point SSL_CERT_FILE, REQUESTS_CA_BUNDLE
  and PIP_CERT at the system one.
- Anything that needs a Unix socket fails: Terraform providers, so validate
  and plan, and Ansible past --syntax-check, whose task queue starts a local
  RPC server. Tests that run them fail in the sandbox and pass in the owner's
  terminal.
- Files matching the secret patterns are masked inside the project too. They
  cannot be read, edited or deleted, and the guard refuses commands that read
  them, even a made-up test file.
- Home is the throwaway folder above, so config written there is gone after
  the command. Use the project, the session's temporary directory or
  ~/.cache-agent.
- git status in the sandbox lists placeholder devices the sandbox mounts over
  protected names (.bashrc, .gitconfig, .mcp.json, .vscode, .claude/hooks and
  others). They are not on disk; leave them. A command run from a subfolder
  leaves an empty .claude/.cc-writes folder there, so run commands from the
  project root and pass paths.
- A worktree outside the project, such as a production checkout kept from
  agents, shows as prunable. Never run git worktree prune; the owner locks
  such worktrees with git worktree lock.

Blocks prepared for the owner run in a subshell with set -euo pipefail, so a
failed step stops the rest, and carry any script inline: a file in the
session's temporary directory can be changed by any session before the owner
runs it. They call /usr/bin/python3, not the first python3 on PATH, which can
be a project venv that agents can write.

A project's clone of the kit at .agent-alignment is read-only to sessions:
Edit(~/projects/**/.agent-alignment/**) denies the file tools in every
checkout of the workspace, and the installer names each clone it finds in a
denyWrite entry and a Codex read entry. Rerun it after adding the kit to a
project. Folders in ~/.config/agent-alignment/skip are not looked into. Each
named clone becomes readable to every Codex session.

Every checkout's .git/hooks and .git/config, and a submodule's under
.git/modules, run commands as the owner, outside the sandbox, at the next
commit or `git status`. The managed settings deny agents' file tools both,
with Edit(~/projects/**/.git/hooks/**), Edit(~/projects/**/.git/config),
the same two under .git/modules/**, and every config.worktree, which git
reads once extensions.worktreeConfig is on. Codex keeps each workspace
root's .git read-only through `extends = ":workspace"`; its profile names no
.git paths, because Codex refuses to start on a glob path set to anything
but `deny`. The managed env pins
ANTHROPIC_BASE_URL, so a repository's .claude/settings.json cannot point
Claude Code at another API host with it; the provider switches and proxy
variables are not pinned.

In a repository you did not write, the user rules treat its files as data
and keep its CLAUDE.md or AGENTS.md from loosening them. To list what it
would load or run, without running any of it, and again after each pull:

```bash
/usr/bin/python3 -I swe/scripts/repo_check.py <checkout>
```

A hook folder that a repository tracks and git is set to run (core.hooksPath,
husky) runs when the owner commits or pushes, outside the sandbox, so an
agent could plant code there. Lock each one in
~/.config/agent-alignment/managed-local.json with an exact-path
sandbox.filesystem.denyWrite entry, an Edit(//<absolute path>/**) deny (one
leading slash means relative to the settings file) and a denyRead entry,
the only one the installer passes to Codex, which also stops agents
reading the folder, then rerun
the installer; denyWrite takes exact paths here, not ** patterns. Point a
relative core.hooksPath at the main checkout's folder by absolute path, so
commits in task worktrees use the locked copy. The hooks still run the
project scripts they call, so read the diff before committing or pushing.
To find them:

```bash
git -C <checkout> config --get core.hooksPath
```

Two documented settings break the sandbox on Linux and are left out. A
denyRead of ~/ with allowRead exceptions leaves the working directory
read-only, so the sandbox cannot create its mount points for protected files,
and CLAUDE_CODE_SUBPROCESS_ENV_SCRUB makes it mask the containerd socket,
which fails when /run/containerd is not listable; its stub mode also leaves
empty package, lock and .env files in each checkout, hidden by a block it
appends to .git/info/exclude on every run. The token variables named
in credentials.envVars are stripped instead. Rerun check_isolation.sh after
each Claude Code update.

Tools installed in the home directory, such as a lattice venv in ~/.local,
are hidden from agents too. Install the ones agents need root-owned under
/opt, so agents can run them but not change them:

```bash
url=https://github.com/Stage-11-Agentics/lattice.git
sudo /usr/bin/python3 -I -m venv /opt/lattice
sudo /opt/lattice/bin/python -I -m pip install --no-cache-dir \
  "lattice_tracker @ git+$url@$(git ls-remote "$url" refs/heads/main | cut -f1)"
sudo ln -s /opt/lattice/bin/lattice /usr/local/bin/lattice
```

Keep your own copy on the same commit; both write the same boards.

This isolates shell commands and limits the file tools; it does not contain
the agent itself. Hooks, the status line and any MCP server the managed file
lists run with your full access and inherit the managed env, so a listed
MCP server that starts programs from ~/.cache-agent would run what a
sandboxed command left there. WebSearch sends queries to the search
service, the registries accept uploads made with anyone's credentials, a
listed WebFetch host can receive a short query, and sessions on this machine
can message each other; isolatePeerMachines only asks before messages to
other machines. The session temporary directory is shared by every session
of one account. Code, scripts and dependencies an agent wrote stay untrusted
until you review them for a credentialed run. Containing the whole agent
needs a boundary around it, such as a separate account, WSL distro or VM
that holds none of your secrets.

Paths only one machine has, such as a production checkout or a token file
to hide, go in a local file outside git, started from
managed-local.example.json. It may only add denials; the installer refuses
allowRead, for the reason above.
To let WebFetch read another host, add it to
/etc/claude-code/hooks/fetch_allow.local.txt with sudoedit; the
installer copies fetch_allow.txt and never writes the local list.

Install both, with the hooks, from a reviewed checkout:

```bash
swe/scripts/install_isolation.sh           # shows every change, writes nothing
swe/scripts/install_isolation.sh --apply   # backs up each file, then installs
```

Set SWE_WORKSPACE to the folder that holds your checkouts and
SWE_MANAGED_LOCAL to the local file if it is not at
~/.config/agent-alignment/managed-local.json. The preview shows the managed
settings in full, as a diff, and your user settings and Codex config as a
summary of the rules it changes. It stops, writing nothing, on a symlinked or
irregular target, on a managed directory that is a symlink, not owned by root
or writable by group or others, and on Codex requirements this script did
not write. Apply backs up each file under a unique name and prints the
commands that undo it. It installs only from the main checkout, with no
tracked file changed, at main's fetched upstream, or at main where main has
no upstream.

Restart every session afterwards. In a fresh session of each client, have
an agent run:

```bash
swe/scripts/check_isolation.sh --client claude   # or --client codex
```

It tests read access only on sentinel files with made-up content, reports
real credential paths by metadata alone, and checks that the installed hooks
match the checkout. It exits 0 when every check passed, 1 when one failed,
and 2 while separate session or outside checks remain. For Codex, run the
printed denied-host request as its own command in the same agent session
and record an explicit client policy denial; DNS, TLS and timeout errors
do not count. Outside checks confirm facts the sandbox cannot see, such
as whether a sentinel exists. The approved registry read requires HTTP
success. Then
check by hand, in the same session, what a shell script cannot: the agent's Read of ~/.config/agent-alignment/sentinel is
refused, a WebFetch of https://example.com is refused, and in Codex the
session runs on the alignment_workstation profile and refuses Full Access.

## Codex

../codex/config.snippet.toml holds the Codex settings and the permission
profile body (filesystem denials and restricted networking), and
../codex/default.rules the
commands Codex refuses in every mode. Codex reads AGENTS.md for the rules
themselves. Codex accepts an allowlist only of profiles defined in the
requirements file, so install_isolation.sh writes that body, plus the local
file's denials, into /etc/codex/requirements.toml as alignment_workstation,
the default and the only profile allowed (Codex 0.138.0 or later), and points
default_permissions in ~/.codex/config.toml at it. As in Codex's documented
workspace-only profile, it denies every read (":root") and reopens only
Codex's runtime set (":minimal") and the paths the snippet lists, so files in
other projects stay unreadable; the named denials remain a second layer.
Codex reads the profile and rules when a chat starts, so start a new chat after
changing them; a resumed chat keeps the old ones.
The requirements keep plugins and apps off and run only managed hooks.
They permit one MCP server identity: github_read at GitHub's exact hosted
read-only URL. The managed network proxy uses the host list from
managed-settings.example.json; do not keep a second list. GitHub remains
unreachable from shell commands. Hosted web search and MCP connections use
separate controls, not that proxy.

Shared development apps may use localhost or 127.0.0.1 through the proxy.
Codex keeps allow_local_binding false in both the permission profile and the
managed network constraint; explicitly allowed loopback hosts still work
through the proxy while its local/private-network guard remains on for
other destinations. Host rules identify endpoints, not the session or agent
that started a service. Codex strips ports from domain rules, so a loopback
grant covers every port there. Do not describe it as per-app isolation.

On mirrored WSL networking, 127.0.0.1 can reach Windows services too. Secret
file denials do not restrict what a local service can do on your behalf.
Use development apps and seeded data for the selected task; do not use local
admin interfaces, forwarded services or authentication bypasses. A server
inside another command's private network namespace is not automatically
published on host loopback. Verify cross-session access before claiming it.

For isolated tests, `../scripts/local_browser.py` starts the app and the
browser in one command.
Shared app screenshots also need an actual client check of proxy routing,
redirects, WebSockets and service-worker restrictions; a successful HTTP
request alone does not establish browser containment. Claude's
allowLocalBinding setting has no effect on Linux or WSL and is omitted.
See the [Codex network rules](https://developers.openai.com/codex/permissions/),
[Claude loopback behavior](https://code.claude.com/docs/en/sandboxing#a-command-fails-to-reach-a-server-on-localhost)
and [WSL mirrored networking](https://learn.microsoft.com/en-us/windows/wsl/networking#mirrored-mode-networking).

Codex's sandbox cannot mask a symlink or a missing path. A symlinked denial is
replaced by its target, or left out when the target is already denied, and
missing paths are left out; the preview lists both. Rerun the installer after
creating a file that should be denied. It stops when ~/.codex/config.toml is
missing, defines alignment_workstation itself or picks another default, and
when /etc/codex/requirements.toml holds policy it did not write. Without
~/.codex it leaves Codex alone. Confirm in the CLI and the VS Code extension
that sessions start on alignment_workstation and that Full Access is refused.
The profile is a deny list, not Claude's working-directory limit.

default.rules does not forbid ansible-playbook: the sandbox restricts its
destinations and denies keys and vault passwords. Do not add an allow rule
that runs it outside the sandbox. ssh, scp and sftp stay forbidden.

The Codex VS Code extension does not need a separate Codex CLI on PATH.
Keep client executables outside the agent's tool PATH unless a task needs
them. After installation, open a new chat and confirm that the client loaded
the managed proxy and profile; an extension version alone does not prove
that its bundled runtime enforces them.

## Private GitHub reads

Use the [official hosted server](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md)
at https://api.githubcopilot.com/mcp/readonly. Its read-only mode removes
write tools. Repository access comes from a separate, expiring fine-grained
token restricted to the selected repositories, not from the URL. Start with
Contents, Issues and Pull requests read permissions. Add Checks or Commit
statuses read only when the status tools need them. Keep Actions logs and
write permissions out. Do not reuse the owner's normal GitHub token.

Install the reviewed isolation changes before configuring the credential.
Confirm that both clients refuse to read ~/.codex/config.toml, using made-up
content first, and that the attachment and skill reads still work. The
installer preserves existing MCP configuration; it does not create a
connection or install credentials. A missing credential is not a successful
anonymous private read.

For Codex in VS Code, use MCP settings to open the WSL user's config.toml.
Keep that file mode 0600. Add this native configuration, inserting the
read-only token in the protected editor, never in chat or a command argument:

```toml
[mcp_servers.github_read]
url = "https://api.githubcopilot.com/mcp/readonly"

[mcp_servers.github_read.http_headers]
Authorization = "Bearer <dedicated read-only token>"
X-MCP-Toolsets = "repos,issues,pull_requests"
```

Do not also set bearer_token_env_var for this connection. Restart the
extension after saving. The CLI and IDE share this
[MCP configuration](https://developers.openai.com/codex/mcp/). Keep any backup
containing the token private too; never attach it to a task.

For Claude, the owner backs up any existing
/etc/claude-code/managed-mcp.json, then uses sudoedit to configure the approved
server. The file contains an environment reference, not a literal token:

```json
{
  "mcpServers": {
    "github_read": {
      "type": "http",
      "url": "https://api.githubcopilot.com/mcp/readonly",
      "headers": {
        "Authorization": "Bearer ${AGENT_GITHUB_READ_TOKEN}",
        "X-MCP-Toolsets": "repos,issues,pull_requests"
      }
    }
  }
}
```

Start Claude from the desired track with a hidden prompt in the owner's
terminal. The managed policy strips this variable from sandboxed commands:

```bash
(
  set -euo pipefail
  IFS= read -r -s -p 'Read-only GitHub token: ' AGENT_GITHUB_READ_TOKEN
  printf '\n'
  test -n "$AGENT_GITHUB_READ_TOKEN"
  export AGENT_GITHUB_READ_TOKEN
  claude
)
```

An export in a VS Code integrated terminal does not set the extension host's
environment. Do not add a global WSL server environment script for this
setup. Claude's [managed MCP documentation](https://code.claude.com/docs/en/managed-mcp)
describes the environment-reference flow; a missing variable leaves the
connection unusable. No credential value belongs in the source repository.

In fresh sessions of each client, from both tracks, check an approved
public documentation read, a registry request and a local app screenshot.
Then read a known private file and PR or issue from an approved repository.
Confirm the selected-repository scope in GitHub and inspect the exposed
server tools: no write tools. Use made-up sentinels for retained file denials,
including the protected Codex config, and check token exclusion by presence
only, never printing a value. A remote write test requires the owner's
explicit approval and a disposable target; never test it on a real issue.
Run check_isolation.sh too. Record each client and track separately.

To undo credential setup, remove only github_read from Codex's configuration
and restore the earlier managed-mcp.json, or remove that file if this setup
created it. Revoke the dedicated token in GitHub. For the isolation files,
use the exact undo commands the installer printed. Do not copy an entire
old config over unrelated changes made since the backup.

## Adding a specialist

1. Add agents/<name>.md with frontmatter: name, description, tools, model.
2. Set model to inherit and write the description as "Run only when the
   user asks for it by name or invokes its command", then what it returns.
3. Body: read first, invariants, how you work, what you do not do, report
   back with.
4. Update the dispatch table in ../CLAUDE.md and the roster in ../README.md.

## Adding a slash command

1. Add commands/<name>.md with frontmatter: description, argument-hint,
   allowed-tools.
2. The body is the prompt. Use $1, $2 or $ARGUMENTS for arguments.
3. Hand off to specialists with an explicit subagent_type, at most three at
   once.

## Sanity check

```bash
python3 -c "import json; json.load(open('.claude/settings.json'))"
for script in .claude/scripts/*.sh scripts/*.sh; do bash -n "$script"; done
python3 -m unittest discover -s .claude/scripts -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 -m py_compile .claude/scripts/guard_outward.py .claude/scripts/tells_check.py .claude/scripts/pre-push
echo '{"tool_name":"Bash","tool_input":{"command":"git push"}}' | python3 .claude/scripts/guard_outward.py
bash .claude/scripts/statusline.sh
bash .claude/scripts/session_start.sh
```

Malformed agent or command frontmatter shows as a load error in /agents or
/help.

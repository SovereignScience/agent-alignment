#!/usr/bin/env bash
# Try this checkout's rules on this machine, then go back. Run it yourself in a
# terminal; sessions cannot write these files. apply runs only where
# install_isolation.sh --apply does: the main checkout, on main, with no
# tracked file changed and nothing staged, at main's fetched upstream. status
# and revert run anywhere.
#
#   swe/scripts/switch_rules.sh status [--exit-code]      what would change; changes none of those files
#   swe/scripts/switch_rules.sh apply [--context <file>]  save what is installed, then install this checkout
#   swe/scripts/switch_rules.sh revert [<snapshot>]       put a saved state back
#
# apply first saves every file it may touch under
# ~/.config/agent-alignment/snapshots/<time>/. Then it:
#   1. runs install_isolation.sh --apply: the managed settings, hooks and Codex profile;
#   2. merges this checkout's changes to the user rules template (user/CLAUDE.md)
#      into ~/.claude/CLAUDE.md and ~/.codex/AGENTS.md, keeping what you filled in;
#   3. copies codex/default.rules to ~/.codex/rules/, if ~/.codex exists;
#   4. where this repository has a pre-push hook, refreshes it with the kit's
#      push check and puts the kit's pre-commit and commit-msg privacy check
#      beside it, leaving another tool's commit hook alone;
#   5. with --context, installs that file as this repository's board context;
#   6. installs every committed agent and slash command of the kit in the user-level
#      folders that every project loads, each with a note naming this folder.
#      A user-level agent or command that is not the kit's is left alone.
# Answer no to step 1 and nothing is installed: the snapshot stays as a saved
# copy, and a plain revert does not count it as an apply. apply and revert
# refuse a board folder or context that is a link.
# status --exit-code also answers by exit status, for a script: 0 when apply
# would change nothing, 3 when it would change something, 2 when it could not
# go ahead. Any other status is an error.
# revert restores each saved file and removes any that did not exist when the
# snapshot was taken. With no name it goes back to the state before the first
# apply that has not been reverted, however many times apply ran since, and
# refuses when there is no such apply. Name a snapshot folder to go to that one. Restart every Claude Code and Codex
# session after either.
#
# Template changes are worked out against the version each installed copy was
# made from: the committed version of user/CLAUDE.md it differs from least, or
# SWE_RULES_BASE when set. A change that collides with your own edits stops
# apply before anything is written.
# SWE_WORKSPACE is the folder that holds your checkouts. install_isolation.sh
# needs it; unset, it is taken to be the folder this checkout is in.
# SWE_ETC and SWE_CODEX_ETC replace /etc/claude-code and /etc/codex, for tests.
set -euo pipefail

swe="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
etc="${SWE_ETC:-/etc/claude-code}"
codex_etc="${SWE_CODEX_ETC:-/etc/codex}"
store="$HOME/.config/agent-alignment/snapshots"
marker="$HOME/.config/agent-alignment/before"
common="$(git -C "$swe" rev-parse --path-format=absolute --git-common-dir)"
root="$(dirname "$common")"
hooks="$common/hooks"
template="$swe/user/CLAUDE.md"
rules=("$HOME/.claude/CLAUDE.md" "$HOME/.codex/AGENTS.md")
codex_rules="$HOME/.codex/rules/default.rules"
board_context="$root/.lattice/context.md"
files=(
    "$etc/managed-settings.json" "$etc/managed-settings.d/50-local.json"
    "$etc/hooks/guard_outward.py" "$etc/hooks/tells_check.py"
    "$etc/hooks/after_summary.sh" "$etc/hooks/fetch_allow.txt"
    "$codex_etc/requirements.toml"
    "$HOME/.claude/settings.json" "$HOME/.codex/config.toml" "${rules[@]}" "$codex_rules"
    "$board_context"
)
source "$swe/scripts/kit_files.sh"
for hook in "${kit_hooks[@]}"; do
    files+=("$hooks/$hook")
done
# The kit's committed agents and slash commands, installed where every project
# loads them. They are listed from HEAD, which kit_installable compares the
# files with, so a file that is only staged or untracked is never installed.
listed="$(git -C "$swe" ls-tree --name-only HEAD .claude/agents/ .claude/commands/)"
kit_sources=()
while IFS= read -r path; do
    [[ $path != *.md ]] || kit_sources+=("$swe/$path")
done <<<"$listed"
kit_targets=()
for source in "${kit_sources[@]}"; do
    kit_targets+=("$HOME/.claude/$(basename "$(dirname "$source")")/$(basename "$source")")
done
files+=("${kit_targets[@]}")
# Copies an earlier install left whose source the kit no longer has: they carry
# the kit's note and are not among today's targets. apply removes them.
kit_stale=()
for installed in "$HOME"/.claude/agents/*.md "$HOME"/.claude/commands/*.md; do
    [ -f "$installed" ] && [ ! -L "$installed" ] && grep -qF "$kit_mark" "$installed" || continue
    current=no
    for target in "${kit_targets[@]}"; do [ "$target" != "$installed" ] || current=yes; done
    [ "$current" = yes ] || kit_stale+=("$installed")
done
files+=("${kit_stale[@]}")

usage() {
    echo "usage: $0 status [--exit-code] | apply [--context <file>] | revert [<snapshot>]" >&2
    exit 64
}
die() { echo "switch_rules: $*" >&2; exit 1; }
known() {
    local f
    for f in "${files[@]}"; do [ "$f" != "$1" ] || return 0; done
    # A kit agent or command an older kit installed, under a name the kit no longer has.
    case "$1" in
        "$HOME/.claude/agents/"*.md|"$HOME/.claude/commands/"*.md)
            [[ "${1#"$HOME/.claude/"*/}" != */* ]] && return 0 ;;
    esac
    return 1
}
# Sessions can write the board folder, so its context is saved and put back only
# where neither it nor the folder is a link to somewhere else.
context_plain() {
    [ ! -L "$root/.lattice" ] && [ ! -L "$board_context" ] && { [ ! -e "$board_context" ] || [ -f "$board_context" ]; }
}
# Puts a copy of $1 in the context's place, from inside the checked board folder,
# as a new file: nothing is written through what was there.
put_context() (
    from="$(realpath -- "$1")"
    at="$(cd -P "$root" && pwd)/.lattice"
    cd -P "$root/.lattice"
    [ "$PWD" = "$at" ] || die "$root/.lattice is a link; its context was left alone"
    new="$(mktemp ./.context.XXXXXX)"
    trap 'rm -f -- "$new"' EXIT
    cp -p -- "$from" "$new"
    mv -fT -- "$new" context.md
)
managed() { case "$1" in "$etc"/*|"$codex_etc"/*) return 0 ;; *) return 1 ;; esac; }
latest_snapshot() { { find "$store" -mindepth 1 -maxdepth 1 -type d 2>/dev/null || true; } | sort | tail -n 1; }
# The snapshot a plain revert goes back to: the one taken before the first
# apply that has not been reverted. Empty when nothing is applied.
revert_target() {
    local name
    name="$(basename "$(cat "$marker" 2>/dev/null || true)")"
    if [ -n "$name" ] && [ -f "$store/$name/manifest" ]; then echo "$store/$name"; fi
}
# The committed template version an installed copy was made from.
base_of() {
    local file=$1 rev best="" least="" n
    if [ -n "${SWE_RULES_BASE:-}" ]; then
        git -C "$swe" show "$SWE_RULES_BASE:./user/CLAUDE.md" 2>/dev/null \
            || die "no user rules template at $SWE_RULES_BASE"
        return
    fi
    for rev in $(git -C "$swe" log --format=%H -- user/CLAUDE.md); do
        n=$(git -C "$swe" show "$rev:./user/CLAUDE.md" | diff - "$file" | grep -c '^[<>]' || true)
        if [ -z "$least" ] || [ "$n" -lt "$least" ]; then least=$n best=$rev; fi
    done
    [ -n "$best" ] || die "no committed user rules template in this checkout; set SWE_RULES_BASE"
    git -C "$swe" show "$best:./user/CLAUDE.md"
}

export SWE_WORKSPACE="${SWE_WORKSPACE:-$(dirname "$root")}"
work="$(private_folder)"
# The snapshot of an apply that has begun to install and not yet finished.
applying=""
trap 'code=$?; rm -rf "$work"; [ -z "$applying" ] || echo "switch_rules: the install stopped part way (exit $code). To put back what was saved: $0 revert $applying" >&2' EXIT

# The installed rules with this checkout's template changes merged in, one
# file per installed copy. Returns 1 when a change collides with local edits.
merge_rules() {
    local i=0 file clean=0
    for file in "${rules[@]}"; do
        i=$((i + 1))
        [ -f "$file" ] || continue
        base_of "$file" > "$work/base"
        if ! git merge-file -p "$file" "$work/base" "$template" > "$work/$i.merged" 2>/dev/null; then
            echo "collision  $file: a template change touches lines you edited; merge it by hand"
            rm -f "$work/$i.merged"
            clean=1
        fi
    done
    return "$clean"
}

[ $# -ge 1 ] || usage
action=$1
shift
case $action in
status)
    answer=no pending=0 blocked=0
    if [ "${1:-}" = --exit-code ]; then answer=yes; shift; fi
    [ $# -eq 0 ] || usage
    echo "This checkout: $(git -C "$swe" rev-parse --abbrev-ref HEAD) at $(git -C "$swe" rev-parse --short HEAD)"
    if preview=$(bash "$swe/scripts/install_isolation.sh" 2>&1); then
        printf '%s\n' "$preview"
        if grep -q '^== ' <<<"$preview"; then pending=1; fi
    else
        printf '%s\n' "$preview"
        echo "install_isolation.sh stopped; see the lines above"
        blocked=1
    fi
    merge_rules || blocked=1
    i=0
    for file in "${rules[@]}"; do
        i=$((i + 1))
        if [ ! -f "$file" ]; then
            echo "absent     $file (install the filled-in template once by hand)"
        elif [ ! -f "$work/$i.merged" ]; then
            :
        elif cmp -s "$file" "$work/$i.merged"; then
            echo "unchanged  $file"
        else
            echo "would merge template changes into $file"
            pending=1
        fi
    done
    if [ ! -d "$HOME/.codex" ]; then
        :
    elif cmp -s "$codex_rules" "$swe/codex/default.rules"; then
        echo "unchanged  $codex_rules"
    else
        echo "would update $codex_rules"
        pending=1
    fi
    if [ ! -f "$hooks/pre-push" ]; then
        echo "absent     $hooks/pre-push (left alone)"
    elif [ -L "$hooks/pre-push" ]; then
        echo "linked     $hooks/pre-push follows the file it points to (left alone)"
    else
        stale=no
        for hook in "${kit_hooks[@]}"; do
            if foreign_hook "$hooks/$hook"; then
                echo "foreign    $hooks/$hook is another tool's (left alone)"
            elif ! cmp -s "$hooks/$hook" "$swe/.claude/scripts/$hook"; then
                stale=yes
            fi
        done
        if [ "$stale" = no ]; then
            echo "unchanged  the Git hooks in $hooks"
        else
            echo "would update the Git hooks in $hooks"
            pending=1
        fi
    fi
    current=0
    for i in "${!kit_sources[@]}"; do
        if cmp -s <(render "${kit_sources[$i]}") "${kit_targets[$i]}"; then
            current=$((current + 1))
        elif [ -e "${kit_targets[$i]}" ]; then
            echo "would update ${kit_targets[$i]}"; pending=1
        else
            echo "would install ${kit_targets[$i]}"; pending=1
        fi
    done
    for installed in "${kit_stale[@]}"; do echo "would remove $installed (the kit no longer has it)"; pending=1; done
    echo "unchanged  $current of ${#kit_sources[@]} kit agents and commands"
    if [ -f "$HOME/.codex/AGENTS.md" ]; then
        size=$({ cat "$HOME/.codex/AGENTS.md" "$root/AGENTS.md" "$swe/AGENTS.md" 2>/dev/null || true; } | wc -c)
        limit=$({ sed -n 's/^project_doc_max_bytes *= *\([0-9]*\).*/\1/p' "$HOME/.codex/config.toml" 2>/dev/null || true; } | head -n 1)
        if [ "$size" -gt "${limit:-32768}" ]; then
            echo "warning    Codex instruction files total $size bytes, over its limit of ${limit:-32768}, and the rest is dropped silently; set project_doc_max_bytes in ~/.codex/config.toml"
        fi
    fi
    target="$(revert_target)"
    echo "Revert goes back to: ${target:-nothing, no apply is waiting to be reverted}"
    if [ "$answer" = yes ] && [ "$blocked" = 1 ]; then exit 2; fi
    if [ "$answer" = yes ] && [ "$pending" = 1 ]; then exit 3; fi
    ;;
apply)
    context=""
    if [ $# -gt 0 ]; then
        [ $# -eq 2 ] && [ "$1" = --context ] || usage
        context=$2
        [ -f "$context" ] || die "no context file $context"
        [ -d "$root/.lattice" ] || die "no board at $root/.lattice for --context; nothing was written"
    fi
    context_plain || die "$root/.lattice or its context.md is a link or not a plain file; nothing was written"
    merge_rules || die "nothing was written"
    for target in "${kit_targets[@]}"; do
        [ ! -L "$target" ] && [ ! -L "$(dirname "$target")" ] \
            || die "$target or its folder is a link; nothing was written"
    done
    if [ -d "$HOME/.codex" ]; then
        if [ -L "$codex_rules" ] && [ ! -e "$codex_rules" ]; then die "$codex_rules is a link to nothing; nothing was written"; fi
        [ ! -e "$codex_rules" ] || [ -f "$codex_rules" ] || die "$codex_rules is not a file; nothing was written"
        [ ! -e "$(dirname "$codex_rules")" ] || [ -d "$(dirname "$codex_rules")" ] \
            || die "$(dirname "$codex_rules") is not a folder; nothing was written"
    fi
    bash "$swe/scripts/install_isolation.sh" > "$work/preview" 2>&1 \
        || { cat "$work/preview" >&2; die "install_isolation.sh would stop; nothing was written"; }
    reason=$(kit_installable) || die "$reason; nothing was written"
    snap="$store/$(date -u +%Y%m%dT%H%M%SZ)"
    [ ! -e "$snap" ] || die "snapshot $snap exists; wait a second and rerun"
    mkdir -p "$snap/files"
    chmod 700 "$store" "$snap"
    for file in "${files[@]}"; do
        if [ -f "$file" ]; then
            mkdir -p "$snap/files$(dirname "$file")"
            cp -p "$file" "$snap/files$file"
            printf 'present\t%s\n' "$file"
        else
            printf 'absent\t%s\n' "$file"
        fi
    done > "$snap/manifest"
    first=no
    if [ -z "$(revert_target)" ]; then first=yes; basename "$snap" > "$marker"; fi
    echo "saved      $snap"
    applying="$(basename "$snap")" code=0
    bash "$swe/scripts/install_isolation.sh" --apply || code=$?
    if [ "$code" -eq 3 ]; then
        applying=""
        [ "$first" = no ] || rm -f "$marker"
        die "you answered no, so nothing was installed; $snap is only a saved copy"
    fi
    [ "$code" -eq 0 ] || exit "$code"
    i=0
    for file in "${rules[@]}"; do
        i=$((i + 1))
        if [ -f "$work/$i.merged" ] && ! cmp -s "$file" "$work/$i.merged"; then
            cat "$work/$i.merged" > "$file"
            echo "merged     $file"
        fi
    done
    if [ -d "$HOME/.codex" ] && ! cmp -s "$codex_rules" "$swe/codex/default.rules"; then
        mkdir -p "$(dirname "$codex_rules")"
        cp "$swe/codex/default.rules" "$codex_rules"
        echo "installed  $codex_rules"
    fi
    if [ -f "$hooks/pre-push" ] && [ ! -L "$hooks/pre-push" ]; then
        for hook in "${kit_hooks[@]}"; do
            foreign_hook "$hooks/$hook" || cp "$swe/.claude/scripts/$hook" "$hooks/$hook"
        done
        for hook in pre-push pre-commit commit-msg; do
            foreign_hook "$hooks/$hook" || chmod +x "$hooks/$hook"
        done
        echo "installed  the Git hooks in $hooks"
    fi
    if [ -n "$context" ]; then
        put_context "$context"
        echo "installed  $board_context"
    fi
    for i in "${!kit_sources[@]}"; do
        if ! cmp -s <(render "${kit_sources[$i]}") "${kit_targets[$i]}"; then
            mkdir -p "$(dirname "${kit_targets[$i]}")"
            render "${kit_sources[$i]}" > "${kit_targets[$i]}"
            echo "installed  ${kit_targets[$i]}"
        fi
    done
    for installed in "${kit_stale[@]}"; do
        rm "$installed"
        echo "removed    $installed (the kit no longer has it)"
    done
    applying=""
    echo
    echo "Restart every Claude Code and Codex session. To go back: $0 revert"
    ;;
revert)
    [ $# -le 1 ] || usage
    target="$(revert_target)"
    if [ $# -eq 0 ]; then
        snap="$target"
        [ -n "$snap" ] || die "nothing to revert: no apply since the last revert. Name a snapshot under $store to restore that one."
    else
        snap="$store/$(basename "$1")"
    fi
    [ -f "$snap/manifest" ] || die "no snapshot at $snap"
    while IFS=$'\t' read -r state file; do
        known "$file" || die "$snap/manifest names $file, which this script does not manage"
    done < "$snap/manifest"
    context_plain || die "$root/.lattice or its context.md is a link or not a plain file; nothing was changed"
    read -r -p "Put back the files saved in $snap? [y/N] " answer
    [ "$answer" = y ] || { echo "Nothing changed."; exit 1; }
    while IFS=$'\t' read -r state file; do
        saved="$snap/files$file"
        if [ "$state" = present ]; then
            if [ -f "$file" ] && cmp -s "$saved" "$file"; then
                echo "unchanged  $file"
            elif managed "$file"; then
                sudo install -m "$(stat -c %a "$saved")" -o root -g root "$saved" "$file"
                echo "restored   $file"
            elif [ "$file" = "$board_context" ]; then
                put_context "$saved"
                echo "restored   $file"
            else
                cp -p "$saved" "$file"
                echo "restored   $file"
            fi
        elif [ -e "$file" ]; then
            if managed "$file"; then sudo rm "$file"; else rm "$file"; fi
            echo "removed    $file"
        fi
    done < "$snap/manifest"
    # Kit copies installed after this snapshot, by this script or an older kit,
    # are not in its manifest; they go too.
    for installed in "$HOME"/.claude/agents/*.md "$HOME"/.claude/commands/*.md; do
        [ -f "$installed" ] && [ ! -L "$installed" ] && grep -qF "$kit_mark" "$installed" || continue
        grep -qxF "$(printf 'present\t%s' "$installed")" "$snap/manifest" && continue
        rm "$installed"
        echo "removed    $installed"
    done
    [ "$snap" != "$target" ] || rm -f "$marker"
    echo
    echo "Restart every Claude Code and Codex session."
    ;;
*) usage ;;
esac

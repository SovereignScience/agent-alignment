# Sourced by switch_rules.sh, for how a kit agent or slash command looks once
# installed outside this folder, and by both scripts for the kit's Git hooks
# and how they are told from another tool's. update_all.sh and
# install_isolation.sh also take the owner's skip list from here, and
# install_isolation.sh and switch_rules.sh ask kit_installable before they
# install. Those two and finish_batch.sh keep their working files in a
# private_folder. The caller sets $swe to this kit's swe folder first.

# The workspace folders the owner leaves out of every kit script, one name a
# line. read_skip adds them to the caller's skip array, and fails when there is
# no such file; an empty file leaves out nothing.
skip_file="$HOME/.config/agent-alignment/skip"
read_skip() {
    local line
    [ -f "$skip_file" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line#"${line%%[![:space:]]*}"} && line=${line%"${line##*[![:space:]]}"} && line=${line%/}
        [ -z "$line" ] || skip+=("$line")
    done < "$skip_file"
}

# Makes a new folder that sessions cannot write, unlike one in the usual
# temporary folder, and prints its path. The caller removes it on exit.
private_folder() {
    local parent="$HOME/.config/agent-alignment"
    mkdir -p -m 0700 "$parent" && mktemp -d "$parent/work-XXXXXX"
}

# Whether this kit may be installed: only from the main checkout, which
# sessions cannot write, on main, with no tracked file changed and nothing
# staged, at main's fetched upstream where it has one. Prints the reason and
# fails otherwise; succeeds silently. Each tracked path is compared with HEAD
# here rather than by git status, which index flags, core.ignoreStat and filters
# can keep from seeing a change.
kit_installable() {
    local root top record meta path want
    root="$(dirname "$(git -C "$swe" rev-parse --path-format=absolute --git-common-dir)")"
    top="$(git -C "$swe" rev-parse --show-toplevel)"
    if [ "$top" != "$root" ]; then
        echo "$top is a linked worktree; run this from the main checkout, $root"
        return 1
    fi
    # GIT_DIR and GIT_WORK_TREE can name another checkout than the one the
    # installed files are read from.
    if [ "$(cd -P "$swe" && pwd)" != "$(cd -P "$root" && pwd)/swe" ]; then
        echo "Git answers for $root, but the files to install are in $swe; unset GIT_DIR and GIT_WORK_TREE, then rerun"
        return 1
    fi
    while IFS= read -r -d '' record; do
        meta=${record%%$'\t'*} path=$root/${record#*$'\t'}
        case ${meta%% *} in
            160000) continue ;;
            040000) [ -d "$path" ] && [ ! -L "$path" ] ;;
            120000) [ -L "$path" ] \
                && [ "$(printf %s "$(readlink -- "$path")" | git -C "$root" hash-object --stdin)" = "${meta##* }" ] ;;
            *) [ -f "$path" ] && [ ! -L "$path" ] \
                && [ "$(git -C "$root" hash-object --no-filters -- "$path")" = "${meta##* }" ] ;;
        esac || { echo "$path differs from HEAD; commit or drop the change, then rerun"; return 1; }
    done < <(git -C "$root" ls-tree -r -t -z --full-tree HEAD)
    wait $! || { echo "git could not list the tracked files of $root, so they cannot be vouched for"; return 1; }
    git -C "$root" diff-index --cached --quiet --ignore-submodules=none HEAD -- \
        || { echo "$root has staged changes; commit or unstage them, then rerun"; return 1; }
    [ "$(git -C "$root" symbolic-ref -q HEAD)" = refs/heads/main ] \
        || { echo "$root is not on main; check out main, then rerun"; return 1; }
    if git -C "$root" config --get branch.main.merge >/dev/null; then
        want="$(git -C "$root" rev-parse -q --verify 'main@{upstream}^{commit}')" \
            || { echo "main's upstream was never fetched; fetch it, then rerun"; return 1; }
        [ "$(git -C "$root" rev-parse HEAD)" = "$want" ] \
            || { echo "main is not at its fetched upstream; push or pull main, then rerun"; return 1; }
    fi
}

kit_mark="The kit's files that this names"
kit_note="$kit_mark (the five protocols, CRAFT.md, ADR_TEMPLATE.md, and anything under scripts/ or tools/) are in $swe, whichever project you are in; where the sandbox hides that folder, read them in .agent-alignment/swe at the top of the project's main checkout, and still name $swe in any command for the owner."
# The first line of the kit's push check, which tells it from another tool's hook.
kit_hook_mark="pre-push: show what is about to leave this machine"
# The kit's Git hooks and the files they import, copied together into a
# repository's hooks folder from $swe/.claude/scripts.
kit_hooks=(pre-push pre-commit commit-msg tells_check.py privacy_check.py)
kit_privacy_mark="the kit's privacy check"

# Another tool's pre-commit or commit-msg, or a link in its place, which the
# kit leaves alone.
foreign_hook() {
    case ${1##*/} in pre-commit | commit-msg) ;; *) return 1 ;; esac
    [ -L "$1" ] || { [ -e "$1" ] && ! grep -qF "$kit_privacy_mark" "$1"; }
}

# A kit agent or command as it is installed: the note follows its front matter.
render() {
    awk -v note="$kit_note" '
        NR == 1 && $0 == "---" { print; front = 1; next }
        front && $0 == "---" { print; print ""; print note; front = 0; next }
        NR == 1 { print note; print "" }
        { print }' "$1"
}

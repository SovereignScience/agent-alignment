# Sourced by update_all.sh, board_setup.sh, board_update.sh and finish_batch.sh
# before they write to a repository.
#
#   git_elsewhere <work tree>
#
# The work tree is a physical path. Prints why Git could take a write there into
# another repository, and succeeds, when its .git holds a symbolic link (a single
# hook file aside, which the callers never write through), a file with another
# hard link (object files aside, which Git never rewrites), or Git finds its
# repository or work tree somewhere else. Fails, printing nothing, otherwise.
#
#   board_push <project top>
#
# Pushes main from the project's .lattice to its origin when the push address is
# the one the owner confirmed, kept as lattice-board.remote in the project's Git
# config. Any other address is shown and asked about on the terminal, never
# stdin; y records it and pushes. Fails, having pushed nothing, on any other
# answer, with no terminal, when origin has several push addresses or one that
# carries a user or token, which it never prints, or when the address changes
# before the push.
#
#   board_git_id <project top>
#
# Prints the identity of the project's .lattice/.git: its inode and the time it
# was made, which no session can set, so a folder made later never matches.
# Fails, printing why, when it is not a folder or the file system keeps no such
# time.
#
#   board_pinned <project top>
#
# Succeeds when the project's .lattice/.git is the folder the owner pinned, kept
# as lattice-board.gitdir in the project's Git config. Sessions can move .lattice,
# Git folder and all, and put a Git folder whose settings or hooks run a program
# in its place. With no pin yet, the folder is asked about on the terminal, never
# stdin; y pins it. Fails, printing why, on any other answer, with no terminal,
# or when the folder is not the pinned one. The check and the Git command after
# it look .lattice up separately, so a session that swaps the folder between the
# two is not caught, and a first pin trusts what is there: pin, and run what
# writes to the board, with no session running in the project.
#
#   board_git <project top> <git arguments>
#
# Runs git -C <project top>/.lattice with those arguments when board_pinned
# passes. Otherwise prints why on stderr and fails, having run no Git there.
git_environment_elsewhere() {
    local name configured status=0 fsmonitor_off=no
    # One inherited setting passes, exactly as the owner's shell sets it:
    # core.fsmonitor=false, which only stops Git running a monitor program
    # named in a repository's own config. It stays set for every Git command.
    if [ "${GIT_CONFIG_COUNT-}" = 1 ] && [ "${GIT_CONFIG_KEY_0-}" = core.fsmonitor ] \
            && [ "${GIT_CONFIG_VALUE_0-}" = false ]; then
        fsmonitor_off=yes
    fi
    for name in "${!GIT_@}"; do
        if [ "$fsmonitor_off" = yes ]; then
            case $name in GIT_CONFIG_COUNT|GIT_CONFIG_KEY_0|GIT_CONFIG_VALUE_0) continue ;; esac
        fi
        case $name in
            GIT_DIR|GIT_COMMON_DIR|GIT_WORK_TREE|GIT_IMPLICIT_WORK_TREE|GIT_INDEX_FILE|\
            GIT_OBJECT_DIRECTORY|GIT_ALTERNATE_OBJECT_DIRECTORIES|GIT_GRAFT_FILE|\
            GIT_SHALLOW_FILE|GIT_REPLACE_REF_BASE|GIT_NO_REPLACE_OBJECTS|GIT_PREFIX|\
            GIT_NAMESPACE|GIT_QUARANTINE_PATH|GIT_CONFIG*|GIT_TRACE*)
                echo "$name is set; Git may use another repository or configuration"
                return 0 ;;
        esac
    done
    configured=$(GIT_TRACE2=0 GIT_TRACE2_EVENT=0 GIT_TRACE2_PERF=0 \
        git -C "${1:-$PWD}" config --name-only --get-regexp '^trace2\.(normal|perf|event)target$' 2>/dev/null) || status=$?
    case $status in
        0) echo "$configured is configured; Git tracing may write elsewhere" ;;
        1) return 1 ;;
        *) echo "Git tracing configuration could not be read" ;;
    esac
}

git_elsewhere() {
    local top=$1 git=$1/.git found
    found=$(find -P "$git" -path "$git/hooks/*" -prune -o -type l -print -quit \
        -o -type f -links +1 ! -path "$git/objects/*" -print -quit) \
        || { echo "$(basename "$top")/.git could not be read in full"; return 0; }
    if [ -n "$found" ]; then
        echo "${found#"$(dirname "$top")"/} is a link"
    elif found=$(git_environment_elsewhere "$top"); then
        echo "$found"
    elif [ "$(git -C "$top" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" != "$git" ] \
            || [ "$(git -C "$top" rev-parse --show-toplevel 2>/dev/null)" != "$top" ]; then
        echo "Git finds the repository or work tree of $(basename "$top") elsewhere"
    else
        return 1
    fi
}

board_git_id() {
    local git=$1/.lattice/.git found
    found=$(stat -c '%F %i:%W' -- "$git" 2>/dev/null) || found=""
    if [[ $found != "directory "* ]]; then
        echo "$git is missing or not a folder; step 3b of LATTICE_ONBOARDING.md gives a board a repository of its own"
        return 1
    fi
    found=${found#directory }
    if [[ $found != *:[1-9]* ]]; then
        echo "the file system does not record when $git was made, so it cannot be pinned"
        return 1
    fi
    echo "$found"
}

board_pinned() {
    local top=$1 git=$1/.lattice/.git found pinned status=0 answer
    found=$(board_git_id "$top") || { echo "$found"; return 1; }
    pinned=$(git -C "$top" config --get lattice-board.gitdir) || status=$?
    case $status in
        0) [ "$found" != "$pinned" ] || return 0
           echo "$git is not the board Git folder pinned in the Git config of $top; if you replaced it yourself, check its config and hooks, then run git -C $top config --unset lattice-board.gitdir and run this again at a terminal to pin it"
           return 1 ;;
        1) ;;
        *) echo "lattice-board.gitdir could not be read from the Git config of $top"; return 1 ;;
    esac
    printf "%s is not pinned as the board's Git folder yet.\nPin it? Answer y only with no session running in this project, and if you made it or have checked its config and hooks. [y/N] " \
        "$git" 2>/dev/null >/dev/tty \
        || { echo "$git is not pinned as the board's Git folder yet; run this at a terminal to pin it"; return 1; }
    read -r answer </dev/tty && [[ $answer == [yY] ]] || { echo "$git was not pinned as the board's Git folder"; return 1; }
    git -C "$top" config lattice-board.gitdir "$found"
}

board_git() {
    local top=$1 held
    shift
    held=$(board_pinned "$top") || { echo "$held; no Git was run in the board" >&2; return 1; }
    git -C "$top/.lattice" "$@"
}

board_push() {
    local top=$1 address url scheme authority confirmed answer
    address=$(board_git "$top" remote get-url --push --all origin) || return 1
    if [[ $address == *$'\n'* ]]; then
        echo "the board's origin has more than one push address"; return 1
    fi
    if [[ $address == *[[:cntrl:]]* ]]; then
        echo "the board's push address holds control characters; set it plainly"; return 1
    fi
    # A token rides in the user part: any user for http(s), a password for any other scheme,
    # including Git's <transport>::<address> form.
    url=$address
    if [[ $address =~ ^([A-Za-z0-9][A-Za-z0-9+.-]*)?:: ]]; then url=${address#*::}; fi
    if [[ $url == *://* ]]; then
        scheme=${url%%://*}; scheme=${scheme,,}; authority=${url#*://}; authority=${authority%%/*}
        if [[ $authority == *@* ]] && { [[ $scheme == http || $scheme == https ]] || [[ ${authority%@*} == *:* ]]; }; then
            echo "the board's push address carries a user or token; set it without one"; return 1
        fi
    fi
    confirmed=$(git -C "$top" config --get lattice-board.remote) || confirmed=""
    if [ "$address" != "$confirmed" ]; then
        echo "the board's pushes go to $address"
        if [ -n "$confirmed" ]; then echo "confirmed before: another address"; else echo "confirmed before: none"; fi
        printf 'Push the board to %s? [y/N] ' "$address" 2>/dev/null >/dev/tty \
            || { echo "no terminal to confirm it on; run this yourself at a terminal"; return 1; }
        read -r answer </dev/tty && [[ $answer == [yY] ]] || return 1
        git -C "$top" config lattice-board.remote "$address" || return 1
    fi
    [ "$(board_git "$top" remote get-url --push --all origin)" = "$address" ] \
        || { echo "the board's push address changed after it was checked; nothing was pushed"; return 1; }
    board_git "$top" push -q origin main
}

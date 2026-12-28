#!/bin/sh
set -eu

usage() {
    printf '%s\n' 'Usage: antimatter [--serve | --atoma-host | --smoke | --uninstall | --help]' \
        '  --serve  Serve Antimatter on the local browser without opening a desktop window.' \
        '  --atoma-host  Run the configured Remote workspace and scheduler without a desktop or browser.' \
        '  --smoke  Open the desktop, check renderer startup, and exit.' \
        '  --uninstall  Remove the managed per-user installation and keep your data.' \
        'Set ANTIMATTER_INSTANCE to run a named profile on a separate local port.'
}

if [ "$#" -gt 1 ]; then usage >&2; exit 2; fi
mode=desktop
unset ANTIMATTER_RESTORE_REMOTE
if [ "$#" -eq 1 ]; then
    case $1 in
        --serve) mode=serve ;;
        --atoma-host) mode=host ;;
        --smoke) mode=smoke ;;
        --uninstall) mode=uninstall ;;
        --help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
fi

bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
if [ "$mode" = uninstall ]; then
    if [ ! -x "$bundle/install" ]; then
        echo 'This portable bundle does not manage the Linux installation.' >&2
        exit 2
    fi
    exec "$bundle/install" --uninstall
fi
interpreter=$bundle/bin/nilinterpreter
builder=$bundle/bin/nilbuild
ANTIMATTER_NIL_BUILDER=$builder
ANTIMATTER_NIL_INTERPRETER=$interpreter
programs=$bundle/share/antimatter
ANTIMATTER_BUNDLE_DIR=$bundle
editions=$programs
suffix=
if [ -e "$bundle/antimatter-next.an" ] || [ -e "$bundle/bin/a2e" ]; then
    [ -x "$bundle/bin/a2e" ] && [ -f "$bundle/antimatter-next.an" ] || {
        echo 'Incomplete A2E deployment.' >&2
        exit 2
    }
    suffix=.lz4
    # Keep the everyday Linux profile free. Explicit instances use the
    # existing per-name port and profile selection in instance.sh.
    if [ -z "${ANTIMATTER_INSTANCE+x}" ]; then
        ANTIMATTER_INSTANCE=a2e
        : "${ANTIMATTER_PORT:=47156}"
    fi
fi
ANTIMATTER_SERVER_PROGRAM=$programs/server.nil
ANTIMATTER_RELEASE_VERSION=0.1.0
if [ -f "$programs/release-version" ]; then
    IFS= read -r ANTIMATTER_RELEASE_VERSION < "$programs/release-version"
fi
export ANTIMATTER_BUNDLE_DIR ANTIMATTER_SERVER_PROGRAM ANTIMATTER_RELEASE_VERSION
unset ANTIMATTER_BUNDLED_NODE
if [ -x "$bundle/vendor/nodejs/bin/node" ]; then
    export ANTIMATTER_BUNDLED_NODE="$bundle/vendor/nodejs/bin/node"
fi
provider=$bundle/lib/libnilwebview.so
ANTIMATTER_TEXT_OPENER=$bundle/bin/nilwebview-open-text
export ANTIMATTER_TEXT_OPENER
vendor_defaulted=no
if [ -z "${ANTIMATTER_BEHOLDD_VENDOR:-}" ]; then vendor_defaulted=yes; fi
ANTIMATTER_BEHOLDD_VENDOR=${ANTIMATTER_BEHOLDD_VENDOR:-"$bundle/vendor/beholdd"}
export ANTIMATTER_BEHOLDD_VENDOR
vulkan_vendor_defaulted=no
if [ -z "${ANTIMATTER_LLAMA_VULKAN_VENDOR:-}" ]; then
    vulkan_vendor_defaulted=yes
    export ANTIMATTER_LLAMA_VULKAN_VENDOR="$bundle/vendor/llama-vulkan"
fi
ANTIMATTER_RENDERER_DIR=$programs/renderer
if [ ! -f "$programs/instance.sh" ] || [ ! -x "$interpreter" ] || [ ! -x "$builder" ] || [ ! -f "$programs/server.nil$suffix" ] ||
   [ ! -f "$ANTIMATTER_RENDERER_DIR/index.html" ]; then
    printf '%s\n' 'The Antimatter bundle is incomplete. Extract the entire archive before launching.' >&2
    exit 2
fi

. "$programs/instance.sh"
if [ "$mode" = host ]; then
    if [ -n "${ANTIMATTER_INSTANCE+x}" ] || [ -n "$suffix" ]; then
        echo '[atoma-host] Use the ordinary Linux profile, without a named instance.' >&2
        exit 2
    fi
    if [ "${ANTIMATTER_KEYRING:-auto}" = off ]; then
        echo '[atoma-host] The operating-system keyring is required.' >&2
        exit 2
    fi
fi
antimatter_instance_configure
export ANTIMATTER_RENDERER_DIR ANTIMATTER_NIL_BUILDER ANTIMATTER_NIL_INTERPRETER

session=
server_pid=
desktop_pid=
wait_for_server_drain() {
    drain_attempts=0
    while kill -0 "$server_pid" 2>/dev/null; do
        if [ -f "$session/hag-retiring" ]; then
            [ "$drain_attempts" -lt 360 ] || return 1
        else
            [ "$drain_attempts" -lt 24 ] || return 1
        fi
        drain_attempts=$((drain_attempts + 1))
        sleep 0.25
    done
}

cleanup() {
    if [ -n "$desktop_pid" ]; then
        kill "$desktop_pid" 2>/dev/null || :
        wait "$desktop_pid" 2>/dev/null || :
    fi
    if [ -n "$server_pid" ]; then
        if [ -f "$session/server-ready" ] && : > "$session/server-stop"; then
            wait_for_server_drain || :
        fi
        kill "$server_pid" 2>/dev/null || :
        wait "$server_pid" 2>/dev/null || :
    fi
    if [ -n "$session" ]; then rm -rf -- "$session"; fi
}

valid_release_digest() {
    case $1 in
        *[!a-f0-9]*) return 1 ;;
        *) [ "${#1}" -eq 64 ] ;;
    esac
}

restart_requested() {
    marker=$session/$1
    [ -f "$marker" ] && [ ! -L "$marker" ] &&
        [ "$(stat -c '%u:%a:%h' -- "$marker" 2>/dev/null)" = "$(id -u):600:1" ] || return 1
    if [ "$1" = restart-recovery ]; then
        [ "$(stat -c '%s' -- "$marker" 2>/dev/null)" = 1 ] &&
            [ "$(cat -- "$marker" 2>/dev/null)" = 1 ] || return 1
    fi
    active=$session/recovery-command-active
    if [ -f "$active" ] && [ ! -L "$active" ] &&
        [ "$(stat -c '%u:%a:%h:%s' -- "$active" 2>/dev/null)" = "$(id -u):600:1:1" ] &&
        [ "$(cat -- "$active" 2>/dev/null)" = 1 ]; then
        return 1
    fi
    return 0
}

managed_installation() {
    [ -z "$suffix" ] || return 1
    data_home=${XDG_DATA_HOME:-${HOME:+$HOME/.local/share}}
    case $data_home in /*) ;; *) return 1 ;; esac
    data_home=$(CDPATH='' cd -- "$data_home" 2>/dev/null && pwd -P) || return 1
    managed=$data_home/antimatter-next-install
    releases=$managed/releases
    case $bundle in "$releases/"*) ;; *) return 1 ;; esac
    old_digest=${bundle#"$releases/"}
    valid_release_digest "$old_digest" || return 1
    [ -d "$managed" ] && [ ! -L "$managed" ] &&
        [ "$(stat -c '%u:%a' -- "$managed" 2>/dev/null)" = "$(id -u):700" ] &&
        [ -d "$releases" ] && [ ! -L "$releases" ] || return 1
}

# Keep the managed release reachable for the lifetime of this launcher. Updates
# still take the independent install lock, so they can stage while it is open.
lock_managed_launch() {
    managed_installation || return 0
    lock=$managed/.launch.lock
    if [ -e "$lock" ] || [ -L "$lock" ]; then
        [ -f "$lock" ] && [ ! -L "$lock" ] &&
            [ "$(stat -c '%u:%a:%h' -- "$lock")" = "$(id -u):600:1" ] || return 1
    fi
    previous_umask=$(umask)
    umask 077
    exec 8>>"$lock"
    umask "$previous_umask"
    flock -sn 8 && [ -x "$bundle/antimatter" ] && [ -x "$interpreter" ]
}

select_managed_restart() {
    managed_installation || return 1
    restart_link=$managed/current
    [ -L "$restart_link" ] || return 1
    restart_relative=$(readlink -- "$restart_link") || return 1
    case $restart_relative in releases/*) ;; *) return 1 ;; esac
    next_digest=${restart_relative#releases/}
    valid_release_digest "$next_digest" && [ "$next_digest" != "$old_digest" ] || return 1
    restart_release=$managed/$restart_relative
    next_launcher=$restart_release/antimatter
    [ -d "$restart_release" ] && [ ! -L "$restart_release" ] &&
        [ -f "$next_launcher" ] && [ ! -L "$next_launcher" ] && [ -x "$next_launcher" ] || return 1

    # Use the same relative paths and byte checksum as the installed release.
    # Bound the check even if a purported managed directory has been replaced.
    summary=$(LC_ALL=C timeout --kill-after=2 15 bash -o pipefail -c '
        CDPATH="" cd -- "$1" || exit 1
        unexpected=$(find . -mindepth 1 ! -type d ! -type f -print -quit) || exit 1
        [[ -z $unexpected ]] || exit 1
        find . -type f -print0 | sort -z | xargs -0 sha256sum -- | sha256sum
    ' bash "$restart_release") || return 1
    [ "${summary%% *}" = "$next_digest" ]
}

wait_to_stop() {
    attempts=0
    while kill -0 "$1" 2>/dev/null; do
        [ "$attempts" -lt "$2" ] || return 1
        attempts=$((attempts + 1))
        sleep 0.25
    done
}

close_for_restart() {
    kill "$1" 2>/dev/null || :
    if ! wait_to_stop "$1" 8; then
        kill -KILL "$1" 2>/dev/null || :
        wait_to_stop "$1" 4 || return 1
    fi
    wait "$1" 2>/dev/null || :
}

running_launcher_identity=
if [ "$mode" = desktop ] && [ -f "$bundle/antimatter" ] && [ ! -L "$bundle/antimatter" ]; then
    running_launcher_identity=$(stat -c '%d:%i' -- "$bundle/antimatter" 2>/dev/null) || running_launcher_identity=
fi

recovery_launcher_unchanged() {
    [ -n "$running_launcher_identity" ] && [ -f "$bundle/antimatter" ] &&
        [ ! -L "$bundle/antimatter" ] && [ -x "$bundle/antimatter" ] &&
        [ "$(stat -c '%d:%i' -- "$bundle/antimatter" 2>/dev/null)" = "$running_launcher_identity" ]
}

restart_application() {
    if ! close_for_restart "$desktop_pid"; then
        desktop_pid=
        printf '%s\n' 'The Antimatter desktop did not stop for restart.' >&2
        exit 1
    fi
    desktop_pid=
    if ! ( [ -f "$session/server-ready" ] && : > "$session/server-stop" ) ||
        ! wait_for_server_drain; then
        close_for_restart "$server_pid" || :
        server_pid=
        printf '%s\n' 'The Antimatter server did not stop cleanly for restart.' >&2
        exit 1
    fi
    status=0
    wait "$server_pid" || status=$?
    server_pid=
    if [ "$status" -ne 0 ]; then
        printf '%s\n' 'The Antimatter server exited unsuccessfully during restart.' >&2
        exit "$status"
    fi
    cleanup
    session=
    if [ "$1" = recovery ]; then
        if ! recovery_launcher_unchanged; then
            printf '%s\n' 'The running launcher changed before restarting Antimatter.' >&2
            exit 1
        fi
    else
        if [ ! -L "$restart_link" ] || [ "$(readlink -- "$restart_link")" != "$restart_relative" ]; then
            printf '%s\n' 'The managed current release changed before restarting Antimatter.' >&2
            exit 1
        fi
    fi
    unset ANTIMATTER_SESSION_DIR ANTIMATTER_FOLDER_EXCHANGE
    if [ "$vendor_defaulted" = yes ]; then unset ANTIMATTER_BEHOLDD_VENDOR; fi
    if [ "$vulkan_vendor_defaulted" = yes ]; then unset ANTIMATTER_LLAMA_VULKAN_VENDOR; fi
    exec "$restart_release/antimatter" 8>&-
}

if ! lock_managed_launch; then
    printf '%s\n' 'The managed Antimatter Next installation is being removed or is unavailable.' >&2
    exit 1
fi

if [ "$mode" != serve ] && [ "$mode" != host ]; then
    # The native inspector is local to its desktop window.
    unset WEBKIT_INSPECTOR_SERVER WEBKIT_INSPECTOR_HTTP_SERVER
    if [ ! -f "$programs/desktop.nil$suffix" ] || [ ! -f "$provider" ]; then
        printf '%s\n' 'The Antimatter desktop needs its launcher bytecode and WebView provider.' >&2
        exit 2
    fi
fi
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
session=$(mktemp -d "${TMPDIR:-/tmp}/antimatter-elf.XXXXXXXX")
ANTIMATTER_SESSION_DIR=$session
export ANTIMATTER_SESSION_DIR

desktop_address="http://127.0.0.1:$port/"
if [ -n "$suffix" ]; then
    editions=$session
    for role in server desktop; do
        if [ "$mode" = serve ] && [ "$role" = desktop ]; then continue; fi
        "$bundle/bin/a2e" "$bundle/antimatter-next.an" "$role" \
            "$programs/$role.nil.lz4" "$programs/$role.anpg" "$editions/$role.nil"
    done
    # Run the desktop edition's own address predicate before either
    # hosted process can start. Never fall back after a rejected call.
    if [ "$mode" != serve ]; then
        "$bundle/bin/a2e-nil" --require-true "$bundle/antimatter-next.an" desktop \
            "$programs/desktop.nil.lz4" "$programs/desktop.anpg" \
            antimatter__about_host__trusted_desktop_address "$desktop_address"
    fi
    ANTIMATTER_SERVER_PROGRAM=$editions/server.nil
    export ANTIMATTER_SERVER_PROGRAM
fi

if [ "$mode" = smoke ]; then
    antimatter_instance_profile "$session"
else
    antimatter_instance_profile
fi
mkdir -p -- "$(dirname -- "$ANTIMATTER_STATE_DIR")"

if [ "$mode" = serve ] || [ "$mode" = host ]; then
    unset ANTIMATTER_FOLDER_EXCHANGE
    set --
    if [ "$mode" = host ]; then set -- -- --atoma-host; fi
    "$interpreter" --no-ai --memory-mode=safe "$editions/server.nil" "$@" 8>&- &
    server_pid=$!
    status=0
    wait "$server_pid" || status=$?
    server_pid=
    exit "$status"
fi

# The launch directory is private and new for each process pair. The server
# publishes the marker only after it holds the profile lock and owns the port.
ANTIMATTER_FOLDER_EXCHANGE=$session
export ANTIMATTER_FOLDER_EXCHANGE
if [ "$mode" = desktop ]; then
    export ANTIMATTER_RESTORE_REMOTE=1
fi
"$interpreter" --no-ai --memory-mode=safe "$editions/server.nil" 8>&- &
server_pid=$!
attempts=0
until [ -f "$session/server-ready" ]; do
    if ! kill -0 "$server_pid" 2>/dev/null; then
        status=0
        wait "$server_pid" || status=$?
        server_pid=
        if [ "$status" -eq 0 ]; then status=1; fi
        printf '%s\n' 'The Antimatter server exited before it was ready.' >&2
        exit "$status"
    fi
    # A cold interpreter can spend over 30 seconds loading the server edition
    # during a parallel build. Keep polling for up to a minute while it is alive.
    if [ "$attempts" -ge 240 ]; then
        printf 'The Antimatter server did not become ready at http://127.0.0.1:%s/.\n' "$port" >&2
        exit 1
    fi
    attempts=$((attempts + 1))
    sleep 0.25
done

set --
if [ "$mode" = smoke ]; then set -- --smoke; fi
NILWEBVIEW_APP_ID=co.antimatter.next${ANTIMATTER_INSTANCE:+.instance-$ANTIMATTER_INSTANCE} \
    "$interpreter" --no-ai "$editions/desktop.nil" -- "$provider" "$desktop_address" "$@" 8>&- &
desktop_pid=$!
update_checked=no
recovery_checked=no
while :; do
    if [ "$mode" = desktop ]; then
        if [ "$update_checked" = no ] && restart_requested restart-update; then
            update_checked=yes
            if select_managed_restart; then restart_application update; fi
        fi
        if [ "$recovery_checked" = no ] && restart_requested restart-recovery; then
            recovery_checked=yes
            if recovery_launcher_unchanged; then
                restart_release=$bundle
                restart_application recovery
            fi
        fi
    fi
    if ! kill -0 "$desktop_pid" 2>/dev/null || ! kill -0 "$server_pid" 2>/dev/null; then break; fi
    sleep 0.25
done

status=0
if ! kill -0 "$desktop_pid" 2>/dev/null; then
    wait "$desktop_pid" || status=$?
    desktop_pid=
    exit "$status"
fi
wait "$server_pid" || status=$?
server_pid=
if [ "$status" -eq 0 ]; then status=1; fi
printf '%s\n' 'The Antimatter server stopped while the desktop was open.' >&2
exit "$status"

#!/bin/sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "$project_root/scripts/instance.sh"
antimatter_instance_configure
sdk=${NIL_SDK:-"$project_root/build/nil-sdk"}
if [ -z "${NIL_SDK:-}" ] && [ ! -d "$sdk" ]; then sdk="$project_root/../exec-nil-framework/sdk"; fi
sdk_bin=$sdk
if [ -d "$sdk/bin" ]; then sdk_bin=$sdk/bin; fi
compiler=${NIL_COMPILER:-"$sdk_bin/nilcompiler"}
interpreter=${NIL_INTERPRETER:-"$sdk_bin/nilinterpreter"}
standard=${NIL_STD:-"$sdk/nilstd"}
if [ -z "${NIL_STD:-}" ] && [ "$sdk" = "$project_root/build/nil-sdk" ]; then
    standard="$project_root/build/deps/nil/nilstd/src"
fi
if [ -d "$standard/src" ]; then standard=$standard/src; fi
webview=${NIL_WEBVIEW_ROOT:-"$project_root/build/deps/nil-webview"}
if [ -z "${NIL_WEBVIEW_ROOT:-}" ] && [ ! -d "$webview" ]; then
    webview="$project_root/../exec-nil-framework-webview"
fi

case $(uname -s) in
    Darwin) provider_name=libnilwebview.dylib ;;
    *) provider_name=libnilwebview.so ;;
esac
provider=${NILWEBVIEW_PROVIDER:-"$webview/build/native/$provider_name"}
case $provider in
    /*) ;;
    *) printf '%s\n' 'NILWEBVIEW_PROVIDER must be an absolute library path.' >&2; exit 2 ;;
esac
if [ ! -f "$provider" ]; then
    printf 'WebView provider not found at %s\n' "$provider" >&2
    printf '%s\n' 'Build nil-webview or set NILWEBVIEW_PROVIDER to the built library.' >&2
    exit 2
fi
ANTIMATTER_TEXT_OPENER=$(dirname -- "$provider")/nilwebview-open-text
export ANTIMATTER_TEXT_OPENER
if [ ! -f "$webview/src/nilwebview/folder.matrix" ] || [ ! -f "$webview/src/nilwebview/window_control.matrix" ]; then
    printf '%s\n' 'Use the pinned nil-webview checkout with folder selection and window controls. See readme.md.' >&2
    exit 2
fi

if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != --smoke ]; }; then
    printf '%s\n' 'Usage: scripts/run-desktop.sh [--smoke]' >&2
    exit 2
fi

address="http://127.0.0.1:$port"
ready_token=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
if [ "${#ready_token}" -ne 32 ]; then
    printf '%s\n' 'Cannot generate the Antimatter server readiness token.' >&2
    exit 1
fi

build_dir=$(mktemp -d "${TMPDIR:-/tmp}/antimatter-desktop.XXXXXXXX")
server_pid=
desktop_pid=
cleanup() {
    if [ -n "$desktop_pid" ]; then
        kill "$desktop_pid" 2>/dev/null || :
        wait "$desktop_pid" 2>/dev/null || :
    fi
    if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || :
        wait "$server_pid" 2>/dev/null || :
    fi
    rm -rf -- "$build_dir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -m 700 "$build_dir/folder-chooser"
ANTIMATTER_FOLDER_EXCHANGE=$build_dir/folder-chooser
export ANTIMATTER_FOLDER_EXCHANGE
if [ "${1:-}" = --smoke ]; then
    antimatter_instance_profile "$build_dir"
else
    antimatter_instance_profile
fi

"$compiler" --quiet --no-bundle --sdk-path "$standard" -I "$webview/src" -I "$project_root/backend" \
    -o "$build_dir/desktop.nil" "$project_root/desktop/main.matrix"

ANTIMATTER_READY_TOKEN=$ready_token "$project_root/scripts/serve.sh" &
server_pid=$!
attempts=0
until [ "$(curl --noproxy '*' --silent --fail --max-time 1 "$address/healthz")" = "$ready_token" ]; do
    if ! kill -0 "$server_pid" 2>/dev/null || [ "$attempts" -ge 120 ]; then
        printf 'Antimatter server did not start at %s\n' "$address" >&2
        exit 1
    fi
    attempts=$((attempts + 1))
    sleep 0.25
done

# Match the packaged desktop inspector, which uses no remote debugger.
unset WEBKIT_INSPECTOR_SERVER WEBKIT_INSPECTOR_HTTP_SERVER
if [ -n "${ANTIMATTER_INSTANCE:-}" ]; then
    export NILWEBVIEW_APP_ID="co.antimatter.next.instance-$ANTIMATTER_INSTANCE"
fi
"$interpreter" --no-ai "$build_dir/desktop.nil" -- "$provider" "$address/" "$@" &
desktop_pid=$!
status=0
wait "$desktop_pid" || status=$?
desktop_pid=
exit "$status"

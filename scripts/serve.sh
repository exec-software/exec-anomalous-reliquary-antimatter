#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
. "$root/scripts/instance.sh"
antimatter_instance_configure
sdk=${NIL_SDK:-"$root/build/nil-sdk"}
nil_web=${NIL_WEB_ROOT:-"$root/build/deps/nil-web"}
if [ -z "${NIL_SDK:-}" ] && [ ! -d "$sdk" ]; then sdk="$root/../exec-nil-framework/sdk"; fi
if [ -z "${NIL_WEB_ROOT:-}" ] && [ ! -d "$nil_web" ]; then nil_web="$root/../exec-nil-framework-web"; fi

compiler=${NIL_COMPILER:-"$sdk/nilcompiler"}
interpreter=${NIL_INTERPRETER:-"$sdk/nilinterpreter"}
builder=${NIL_BUILDER:-"$sdk/nilbuild"}
if [ ! -f "$compiler" ] && [ -z "${NIL_COMPILER:-}" ]; then compiler="$sdk/bin/nilcompiler"; fi
if [ ! -f "$interpreter" ] && [ -z "${NIL_INTERPRETER:-}" ]; then interpreter="$sdk/bin/nilinterpreter"; fi
if [ ! -f "$builder" ] && [ -z "${NIL_BUILDER:-}" ]; then builder="$sdk/bin/nilbuild"; fi
stdlib=${NIL_STD:-"$sdk/nilstd"}
if [ -z "${NIL_STD:-}" ] && [ "$sdk" = "$root/build/nil-sdk" ]; then stdlib="$root/build/deps/nil/nilstd/src"; fi
if [ -z "${NIL_STD:-}" ] && [ -d "$stdlib/src" ]; then stdlib="$stdlib/src"; fi

for executable in "$compiler" "$interpreter"; do
    if [ ! -f "$executable" ] || [ ! -x "$executable" ]; then
        printf 'NIL executable unavailable at %s\n' "$executable" >&2
        exit 1
    fi
done
if [ ! -f "$nil_web/src/nilweb/http/client.matrix" ] || [ ! -f "$nil_web/src/nilweb/http/response_framing.matrix" ] ||
   [ ! -f "$nil_web/src/nilweb/http/sse.matrix" ] ||
   ! grep -q 'public start-https-client' "$nil_web/src/nilweb/http/client.matrix"; then
    printf 'Set NIL_WEB_ROOT to the pinned nil-web checkout with the verified HTTPS client. See readme.md.\n' >&2
    exit 1
fi
if [ ! -f "$stdlib/net/socket.ny" ] || ! grep -q 'pub fn resolve_async' "$stdlib/net/socket.ny" ||
   ! grep -q 'pub fn begin_tls' "$stdlib/net/socket.ny" || [ ! -f "$stdlib/security/keyring.ny" ] ||
   ! grep -q 'pub fn replace_verified_rooted_snapshot' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn is_executable' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn create_verified_rooted_tree' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn create_verified_rooted_file' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn probe_verified_rooted_path' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn remove_verified_rooted_entry' "$stdlib/io/file.ny" ||
   ! grep -q 'pub fn read_verified_rooted_snapshot_with_permissions' "$stdlib/io/file.ny" ||
   ! grep -qs 'pub fn start_duplex_verified' "$stdlib/process/process.ny" ||
   ! grep -qs 'pub fn start_detached_verified' "$stdlib/process/process.ny" ||
   ! grep -qs 'pub fn start_background_verified' "$stdlib/process/process.ny" ||
   ! grep -q 'pub fn to_bytes' "$stdlib/text/string_utils.ny" ||
   ! grep -qs 'pub fn prefix_utf16' "$stdlib/text/string_utils.ny" ||
   ! grep -qs 'pub fn decode_base64_bytes' "$stdlib/security/base64.ny" ||
   ! grep -qs 'pub fn listen_private_unix' "$stdlib/net/socket.ny" ||
   ! grep -qs 'pub fn format_utc_iso8601' "$stdlib/datetime/std_time.ny" ||
   ! grep -qs 'pub fn array_items' "$stdlib/nildata/nildata.ny" ||
   ! grep -qs 'pub fn read_regular_stream' "$stdlib/io/file.ny" ||
   ! grep -qs 'pub fn directory_names' "$stdlib/io/file.ny" ||
   ! grep -qs 'pub fn filesystem_space' "$stdlib/io/file.ny" ||
   ! grep -qs 'pub fn read_symbolic_link' "$stdlib/io/file.ny" ||
   ! grep -qs 'pub fn decode_utf8' "$stdlib/text/string_utils.ny" ||
   ! grep -qs 'pub fn inspect_png_jpeg' "$stdlib/image/raster.ny" ||
   ! grep -qs 'pub fn parse_iso8601_timestamp' "$stdlib/datetime/std_time.ny"; then
    printf 'Use the pinned NIL interpreter and standard library for Antimatter. See readme.md.\n' >&2
    exit 1
fi

ANTIMATTER_RENDERER_DIR=${ANTIMATTER_RENDERER_DIR:-"$root/dist"}
antimatter_instance_profile
ANTIMATTER_BEHOLDD_VENDOR=${ANTIMATTER_BEHOLDD_VENDOR:-"$root/vendor/beholdd"}
ANTIMATTER_LLAMA_VULKAN_VENDOR=${ANTIMATTER_LLAMA_VULKAN_VENDOR:-"$root/vendor/llama-vulkan"}
export ANTIMATTER_RENDERER_DIR ANTIMATTER_BEHOLDD_VENDOR ANTIMATTER_LLAMA_VULKAN_VENDOR
if [ ! -f "$ANTIMATTER_RENDERER_DIR/index.html" ]; then
    printf 'Renderer build unavailable at %s. Run npm ci and npm run build.\n' "$ANTIMATTER_RENDERER_DIR" >&2
    exit 1
fi
state_parent=$(dirname -- "$ANTIMATTER_STATE_DIR")
mkdir -p -- "$state_parent"
mkdir -p -- "$root/build"
# Compile into a process-owned directory so simultaneous start attempts cannot
# replace bytecode another interpreter is opening.
build=$(mktemp -d "$root/build/server.XXXXXXXX")
trap 'rm -rf -- "$build"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$compiler" --quiet --no-bundle -I "$stdlib" -I "$nil_web/src" -I "$root/backend" \
    --output "$build/antimatter.nil" "$root/backend/main.matrix" > /dev/null
ANTIMATTER_SESSION_DIR=$build
ANTIMATTER_SERVER_PROGRAM=$build/antimatter.nil
interpreter_dir=$(CDPATH='' cd -- "$(dirname -- "$interpreter")" && pwd -P)
ANTIMATTER_NIL_INTERPRETER=$interpreter_dir/$(basename -- "$interpreter")
ANTIMATTER_NIL_BUILDER=
if [ -f "$builder" ] && [ -x "$builder" ]; then
    builder_dir=$(CDPATH='' cd -- "$(dirname -- "$builder")" && pwd -P)
    ANTIMATTER_NIL_BUILDER=$builder_dir/$(basename -- "$builder")
fi
export ANTIMATTER_SESSION_DIR ANTIMATTER_NIL_BUILDER ANTIMATTER_NIL_INTERPRETER ANTIMATTER_SERVER_PROGRAM
child=
stop() {
    if [ -n "$child" ]; then
        if [ -f "$build/server-ready" ] && : > "$build/server-stop"; then
            attempts=0
            while [ "$attempts" -lt 24 ] && kill -0 "$child" 2>/dev/null; do
                attempts=$((attempts + 1))
                sleep 0.25
            done
        fi
        kill "$child" 2>/dev/null || :
        wait "$child" 2>/dev/null || :
    fi
}
trap 'stop; exit 129' HUP
trap 'stop; exit 130' INT
trap 'stop; exit 143' TERM
"$interpreter" --no-ai --memory-mode=safe "$build/antimatter.nil" &
child=$!
wait "$child"

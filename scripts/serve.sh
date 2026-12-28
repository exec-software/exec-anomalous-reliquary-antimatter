#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
. "$root/scripts/instance.sh"
antimatter_instance_configure
. "$root/scripts/sdk-preflight.sh"
antimatter_sdk_paths "$root"

for executable in "$compiler" "$interpreter"; do
    if [ ! -f "$executable" ] || [ ! -x "$executable" ]; then
        printf 'NIL executable unavailable at %s. Check NIL_SDK and binary overrides.\n' "$executable" >&2
        exit 1
    fi
done
antimatter_check_sdk_sources "$stdlib" "$nil_web"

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

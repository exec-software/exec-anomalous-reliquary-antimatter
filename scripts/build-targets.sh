#!/bin/sh
# Copyright (C) 2008 - 2026 Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
# Djinn owns target selection and the build gate. The existing packager owns
# release flags, dependency validation, licences and the two Matrix compiles.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
cd "$root"
case ${1:-} in linux|anomalous|both|compare) target=$1 ;; *) echo 'Expected linux, anomalous, both or compare' >&2; exit 2 ;; esac
[ "$#" -eq 1 ] || exit 2
# Workstation-specific dependencies stay in the ignored build tree. Only
# known names and absolute paths are accepted. Never evaluate shell text here.
if [ -f build/djinn.paths ]; then
    while IFS='=' read -r key path; do
        case $key in
            NIL_SDK|NIL_STD|NIL_WEB_ROOT|NIL_WEBVIEW_ROOT|NILWEBVIEW_PROVIDER|ANTIMATTER_V55_VENDOR|ANTIMATTER_NODE_RUNTIME|ANTIMATTER_DOOM_RUNTIME|ANTIMATTER_LLAMA_VULKAN_VENDOR|ANTIMATTER_HAG_PAYLOAD|A2E_ROOT|A2E_SIGNING_KEY|ANOMALOUS_ROOT|NODE_BIN|X11_TEST_BIN) ;;
            ''|'#'*) continue ;;
            *) echo "Unknown dependency key: $key" >&2; exit 2 ;;
        esac
        case $path in /*) ;; *) echo "Expected an absolute path for $key" >&2; exit 2 ;; esac
        if ! printenv "$key" >/dev/null; then export "$key=$path"; fi
    done < build/djinn.paths
fi
PATH=${NODE_BIN:+"$NODE_BIN:"}${X11_TEST_BIN:+"$X11_TEST_BIN:"}$PATH
export PATH
a2e=${A2E_ROOT:-"$root/../exec-anomalous-linux-a2eruntime"}
kernel=${ANOMALOUS_ROOT:-"$root/../exec-anomalous"}
out="$root/artifacts"
mkdir -p "$out"
if [ "$target" = compare ]; then
    pair=$(CDPATH='' cd -- "$out/current" && pwd -P) || { echo 'Build both targets first.' >&2; exit 1; }
    [ -d "$pair/linux" ] && [ -d "$pair/anomalous" ] || { echo 'The current build needs both targets.' >&2; exit 1; }
    set -- "$pair/linux" "$pair/anomalous" --report "$pair/comparison.json"
    if [ "${A2E_GUI:-1}" = 1 ]; then set -- "$@" --gui; fi
    exec python3 tests/a2e_compare.py "$@"
fi
if [ "$target" != linux ]; then
    test -f "$a2e/a2e/package.py" && test -f "$a2e/a2e/probe_hosted.py" &&
        test -x "$a2e/tests/verify_profile.sh" &&
        test -f "$kernel/crates/anomalous-native-runtime/src/lib.rs" || {
        echo 'Set A2E_ROOT to a compatible A2E v4 or v5 development runtime and ANOMALOUS_ROOT to the kernel checkout. See docs/a2e.md.' >&2
        exit 1
    }
fi
# Each invocation creates a fresh pair. Never mix a new server with stale assets.
stage=$(mktemp -d "$out/.build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' HUP INT TERM
./scripts/package-elf.sh "$stage/linux"
if [ "$target" != linux ]; then
    (cd "$a2e" && python3 -m a2e.package "$stage/linux" "$stage/anomalous")
    "$a2e/tests/verify_profile.sh" "$kernel" "$stage/anomalous"
    python3 "$a2e/tests/check_delivery.py" "$stage/anomalous"
    python3 "$a2e/tests/check_reliquary.py" "$stage/anomalous"
    python3 "$a2e/tests/check_native.py" "$stage/anomalous"
    if [ "$target" = anomalous ]; then rm -rf -- "$stage/linux"; fi
fi
# Preserve previous releases and atomically replace only the managed link.
name="$(date -u +%Y%m%dT%H%M%SZ)-${stage##*.}"
ln -s "$name" "$stage/.current"
mv -- "$stage" "$out/$name"
trap - EXIT
mv -Tf -- "$out/$name/.current" "$out/current"
printf 'Built %s in %s\n' "$target" "$out/$name"

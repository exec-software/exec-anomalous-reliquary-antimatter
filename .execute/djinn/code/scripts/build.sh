#!/bin/sh
# build.sh — bundle djinn with nilcompiler, then install
# the passing build to .execute/djinn.an.
#
# nilbuild drives the project from nil.project.nildata (the nil.project.v1
# manifest); the bundle target is what ships, because the tool is an embedded
# VM and dir.* has no native lowering — a natively built djinn could not
# walk a tree.  That is measured, not preferred.
#
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
set -eu

script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
code_dir="$(cd -- "$script_dir/.." && pwd)"
exec_dir="$(cd -- "$code_dir/../.." && pwd)"

# SDK discovery, by CAPABILITY rather than by path existence — the same rule
# install-runtime.sh applies.  A directory that merely exists is not an SDK:
# the runtime toolchain is installed once and goes stale, and a stale nilstd
# lacks functions the source calls (directory_names, directory_exists,
# nil.std.markup::escape_text), so building against it fails with confusing
# "undefined identifier" errors that point at the source rather than the SDK.
#
# Two SDK layouts are understood, because the framework ships both:
#   - a flat SDK:        <root>/nilcompiler, <root>/nilstd        (the packaged snapshot)
#   - the framework tree: <root>/build/bin/nilcompiler, <root>/nilstd/src  (the live source)
# The packaged snapshots lag the live source — no snapshot carries both the
# directory functions and nil.std.markup that djinn's doc feature calls — so the
# framework tree is a first-class candidate, not a fallback of last resort.
#
# Each candidate is resolved to a compiler and a stdlib directory, both checked
# for the functions this tool actually calls, and the first capable one wins.
# Bundling falls back to PATH when the sibling interpreter is absent.
# Never combine a partial installation with a different runtime.
bundle_tools() {
    [ -f "$1/nilcompiler" ] && [ -x "$1/nilcompiler" ] &&
        [ -f "$1/nilinterpreter" ] && [ -x "$1/nilinterpreter" ]
}

resolve_sdk() {
    _root="$1"
    # Flat SDK layout.  -f guards against a directory of the same name (the
    # framework repo has a nilcompiler/ source directory at its root, and -x is
    # true for a traversable directory).
    if bundle_tools "$_root" && [ -d "$_root/nilstd" ]; then
        compiler="$_root/nilcompiler"
        stdlib="$_root/nilstd"
        return 0
    fi
    # Framework source-tree layout.
    for _bin in "$_root/build/bin" "$_root/.execute/djinn-void/cmake/bin" "$_root/build/cmake/bin"; do
        if bundle_tools "$_bin" && [ -d "$_root/nilstd/src" ]; then
            compiler="$_bin/nilcompiler"
            stdlib="$_root/nilstd/src"
            return 0
        fi
    done
    return 1
}

# Does this stdlib carry the functions djinn's own source calls?  A stale nilstd
# that lacks these is the failure mode this check exists to catch; it is not a
# general capability audit. Include the bounded I/O and pattern APIs used by audit.
stdlib_is_capable() {
    grep -rqs "pub fn directory_names" "$1" || return 1
    grep -rqs "pub fn directory_exists" "$1" || return 1
    grep -rqs "pub fn escape_text" "$1" || return 1
    for api in read_regular_bytes from_bytes first_match capture_named run_wait; do
        grep -rqs "pub fn $api(" "$1" || return 1
    done
    return 0
}

try_sdk() {
    resolve_sdk "$1" && stdlib_is_capable "$stdlib"
}

try_checkout() {
    framework="$1"
    release_file="$framework/VERSION"
    if [ -f "$release_file" ] && [ ! -L "$release_file" ]; then
        release="$(head -c 257 -- "$release_file")"
        # Never substitute an arbitrary path or pick an unrelated cached version.
        case "$release" in *[!0-9.]*) release="" ;; esac
        if [ "${#release}" -lt 256 ] && printf '%s' "$release" | grep -Eq '^[0-9]+[.][0-9]+[.][0-9]+$'; then
            packages="$framework/.execute/djinn-void/packages"
            try_sdk "$packages/nilf-v$release" && return 0
            try_sdk "$packages/nil-framework-v$release" && return 0
        fi
    fi
    try_sdk "$framework" || try_sdk "$framework/sdk"
}

compiler=""
stdlib=""
# Djinn must not replace the SDK chosen by the application's release environment.
# An explicit override is authoritative, including when it points to an invalid SDK.
if [ -n "${DJINN_SDK:-}" ]; then
    set -- "$DJINN_SDK"
else
    set -- "$exec_dir/djinn-runtime/nil-sdk/bin" \
        "$exec_dir/../../exec-nil-framework" \
        "$exec_dir/../../exec-nilf" \
        "${NIL_SDK:-}"
fi
for candidate do
    [ -n "$candidate" ] && [ -d "$candidate" ] || continue
    if try_checkout "$candidate"; then
        break
    fi
    compiler=""
    stdlib=""
done

if [ -z "$compiler" ] || [ -z "$stdlib" ]; then
    printf 'build: no capable NIL SDK found (need nilcompiler, nilinterpreter and a nilstd with directory, markup, bounded file, pattern and process APIs).  Set DJINN_SDK to a complete NIL framework tree or SDK.\n' >&2
    exit 2
fi

printf '  ..   building djinn with nilcompiler (%s)\n' "$compiler"
mkdir -p "$code_dir/build"

# The bundle: nilcompiler embeds the bytecode and the interpreter, which is
# the shape that runs anywhere the SDK runs and carries dir.* support.
NIL_STRICT_BOUNDS=1 "$compiler" -I "$stdlib" -I "$code_dir/src" \
    "$code_dir/src/main.matrix" -o "$code_dir/build/djinn" >/dev/null

# Install the passing build where the pipeline expects the tool.
# Do not truncate a bundle that another build may still be running.
temporary="$(mktemp "$exec_dir/.djinn-build.XXXXXXXX")"
trap 'rm -f -- "$temporary"' EXIT
install -m 0755 -- "$code_dir/build/djinn" "$temporary"
mv -f -- "$temporary" "$exec_dir/djinn.an"
printf '  ok   djinn built and installed to .execute/djinn.an\n'

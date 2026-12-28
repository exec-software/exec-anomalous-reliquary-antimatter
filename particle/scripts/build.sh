#!/usr/bin/env bash
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# Build Particle, run its checks, and regenerate its manual.
#
# Written in bash rather than Goblin, which is the house shell. Goblin exists as
# a tree and a design, and on this machine it does not run yet; a script that
# cannot be run is not a script. When it runs, this is the first thing to move.
#
# The three frameworks Particle is built against are not vendored and not
# pinned here. Point the variables at your checkouts.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$here"

# An incomplete new checkout must report its own missing parts, even when
# an older build is still present next to it.
particle_sibling() {
  local current="$here/../../exec-nilf$1" legacy="$here/../../exec-nil-framework$1"
  if [[ ! -e "$current" && ! -L "$current" && -d "$legacy" ]]; then
    printf '%s\n' "$legacy"
  else
    printf '%s\n' "$current"
  fi
}

nil_framework="${NIL_FRAMEWORK:-$(particle_sibling '')}"
nil_shell="${NIL_SHELL:-$(particle_sibling -shell)}"
nil_web="${NIL_WEB:-$(particle_sibling -web)}"

compiler="$nil_framework/build/bin/nilcompiler"
# The framework's SDK script puts its CMake build one directory deeper.
if [[ ! -e "$compiler" && -x "$nil_framework/build/cmake/bin/nilcompiler" ]]; then
  compiler="$nil_framework/build/cmake/bin/nilcompiler"
fi
if [[ -f "$nil_framework/nilf.units.json" && ! -f "$nil_framework/nilstd/src/prelude.ny" ]]; then
  echo "Missing the nilstd source unit in $nil_framework." >&2
  echo "Run git submodule update --init --recursive in that checkout, then rebuild NIL." >&2
  exit 1
fi
if [[ ! -x "$compiler" ]]; then
  echo "no compiler at $compiler" >&2
  echo "Set NIL_FRAMEWORK to a built checkout of exec-nilf." >&2
  exit 1
fi
if [[ ! -d "$nil_shell/src/nilshell" ]]; then
  echo "no nil-shell at $nil_shell" >&2
  echo "Set NIL_SHELL to a checkout of exec-nilf-shell." >&2
  exit 1
fi

mkdir -p build

echo "building particle"
"$compiler" \
  -I "$nil_framework/nilstd/src" \
  -I "$nil_shell/src" \
  -I src \
  -o build/particle \
  src/particle/main.matrix >/dev/null

if [[ "${1:-}" == "--build-only" ]]; then
  echo "built  build/particle"
  exit 0
fi

echo "checking"
python3 -I tests/run_tests.py \
  --compiler "$compiler" \
  --nilstd "$nil_framework/nilstd/src" \
  --nilshell "$nil_shell/src"

# The manual needs nil-web's template engine, which nothing else here needs.
# Skipped rather than failed when it is absent: a person building the program
# should not be stopped by a documentation dependency.
if [[ -d "$nil_web/src/nilweb" ]]; then
  echo "generating the manual"
  "$compiler" \
    -I "$nil_framework/nilstd/src" \
    -I "$nil_shell/src" \
    -I "$nil_web/src" \
    -I src \
    -o build/make-docs \
    tools/make-docs.matrix >/dev/null
  ./build/make-docs
else
  echo "skipping the manual: no nil-web at $nil_web"
fi

echo
echo "built  build/particle"

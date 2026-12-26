#!/bin/sh
# setup.sh — the one script a fresh execute-startkit clone runs.
#
# Copyright MMVIII - MMXXVI Execute Software.  All rights reserved.
#
# The layout (docs are in djinn-hoard, which is the gospel):
#
#   .execute/
#   ├── djinn.an           the built tool, installed at the root of .execute
#   │                      (.an: Anomalous has no file extensions; the tool
#   │                      is an embedded VM, so the extension is the same
#   │                      on every OS)
#   ├── djinn/             Djinn's in-source working folder; all code in code/
#   ├── djinn-hoard/       the gospel documents: canon, standards, prompts,
#   │                      templates, profiles.  Everything conforms to this.
#   ├── djinn-runtime/     compiled support applications, versioned.  Support
#   │                      tools are cloned into void, built, and installed
#   │                      here, organized and versioned.  The Enigma
#   │                      databases live under runtime/warehouse.
#   ├── djinn-void/        the void: temp clones, scratch, trash.  Never canon.
#   ├── djinn-templates/   what djinn.an generates from the hoard templates
#   └── djinn-licensing/   licensing artifacts djinn.an produces
#
# Failure rule, earned the hard way: if a step cannot be completed, report a
# partial bootstrap, name the missing step, and exit non-zero.  This script
# never prints "ready" and then points at a tool that does not exist.

set -u

# --name initializes the canon. The Git commit gate is strictly opt-in.
debug_mode=no
project_name=""
install_hook=no
while [ $# -gt 0 ]; do
    case "$1" in
        --debug) debug_mode=yes ;;
        --install-hook) install_hook=yes ;;
        --name|--name=*)
            if [ "$1" = --name ]; then
                shift
                project_name="${1:-}"
            else
                project_name="${1#--name=}"
            fi
            case "$project_name" in
                ''|-*|*-|*--*|*[!a-z0-9-]*)
                    printf '  FAIL --name requires lowercase words separated by hyphens\n' >&2
                    exit 2 ;;
            esac ;;
        *) printf '  FAIL unknown flag: %s\n' "$1"; exit 2 ;;
    esac
    shift
done

root="$(cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
exec_dir="$root/.execute"
missing=""

step()  { printf '  ..   %s\n' "$1"; }
ok()    { printf '  ok   %s\n' "$1"; }
warn()  { printf '  --   %s\n' "$1"; }
fail()  { printf '  FAIL %s\n' "$1"; missing="$missing $1"; }
note()  { if [ "$debug_mode" = yes ]; then printf '  [debug] %s\n' "$1"; fi; }

printf '\nExecute bootstrap — %s\n' "$(basename -- "$root")"
printf -- '------------------------------------------------\n'

# 1. The runtime areas ship with the repo, each carrying a placeholder keep
#    file — they are NOT generated here.  Setup only verifies they exist, and
#    says so honestly when one is missing.  (djinn-hoard and djinn-runtime are
#    checked below / are real content, not placeholders.)
for area in djinn-void djinn-templates djinn-licensing djinn-api djinn-archive \
            djinn-runtime/audits djinn-runtime/logs djinn-runtime/warehouse; do
    if [ -d "$exec_dir/$area" ]; then
        ok "runtime area .execute/$area"
    else
        fail "runtime area .execute/$area is missing (ships with the repo — was it deleted?)"
    fi
done

# 2. The hoard is the single source of truth — the gospel.  Everything,
#    including Djinn itself and every sandbox project, conforms to the files
#    already in djinn-hoard.  If it is gone, nothing can be trusted, so fail.
hoard="$exec_dir/djinn-hoard"
if [ -d "$hoard" ]; then
    ok "hoard present (the gospel): .execute/djinn-hoard"
    # Conformance check: corp docs that exist in both places must match.
    for doc in "$hoard"/*.md; do
        [ -f "$doc" ] || continue
        name="$(basename -- "$doc")"
        if [ -f "$root/docs/$name" ]; then
            if cmp -s "$doc" "$root/docs/$name"; then
                note "hoard conforms: docs/$name"
            else
                warn "docs/$name differs from the hoard copy — hoard wins; reconciled"
                cp -- "$doc" "$root/docs/$name"
            fi
        fi
    done
else
    fail "djinn-hoard is missing — the single source of truth is gone"
fi

# 3. The vault placeholder: sealed Enigma store directory; keys never commit.
if [ ! -e "$exec_dir/djinn-runtime/warehouse/.gitkeep" ]; then
    : > "$exec_dir/djinn-runtime/warehouse/.gitkeep" 2>/dev/null \
        && ok "warehouse placeholder" || warn "warehouse placeholder not written"
fi

# 4. Audit the bootstrap itself — the audit trail starts at birth.
audit="$exec_dir/djinn-runtime/audits/bootstrap-$(date -u +%Y%m%dT%H%M%SZ).nildata"
if printf 'schema is "execute.audit.v1"\nevent is "bootstrap"\nproject is "%s"\nstamp is "%s"\n' \
        "$(basename -- "$root")" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$audit" 2>/dev/null; then
    ok "audit trail entry written"
else
    warn "could not write the audit entry (continuing)"
fi

# 5. Build the project's pinned CLI from source. Never install a stale bundle.
if [ -z "$missing" ]; then
    step 'building the Djinn CLI from source'
    if "$exec_dir/djinn/code/scripts/build.sh"; then
        ok 'djinn.an installed'
    else
        fail 'Djinn build failed. Set DJINN_SDK to the NIL framework tree.'
    fi
fi

# 6. Report honestly.
printf -- '------------------------------------------------\n'
if [ -n "$missing" ]; then
    printf 'PARTIAL BOOTSTRAP.  Missing:%s\n' "$missing"
    printf 'Fix the above, then re-run ./setup.sh\n\n'
    exit 1
fi

# 7. A managed project has one canon. Never replace an edited starter, or
# leave Djinn choosing between a new canon and the original by sort order.
write_canon() {
    cat <<EOF
nildata 1
object
  schema is "djinn.project.v1"
  name is "$1"
  version is "v1-rc.1"
  tags is an array
    item is "matrix"
    item is "ny"
  end array
  areas is an array
    item is "code"
    item is "docs"
    item is "logs"
  end array
  build is an object
    output is "djinn-void"
    install is "djinn-runtime"
    inSourceDebug is "code"
  end object
  audit is an object
    enabled is true
    detectors is an array
      item is "secrets"
      item is "integrity"
    end array
    gateBuild is true
    sweepMinutes is 30
  end object
end object
EOF
}

temporary=""
cleanup_setup() {
    if [ -n "$temporary" ]; then rm -f -- "$temporary"; fi
}
trap cleanup_setup EXIT
trap 'exit 1' HUP INT TERM

existing=""
for candidate in "$root"/djinn.*.nildata; do
    [ -e "$candidate" ] || [ -L "$candidate" ] || continue
    if [ -n "$existing" ] || [ -L "$candidate" ] || [ ! -f "$candidate" ]; then
        fail 'expected one regular djinn.<name>.nildata project canon at the root'
        exit 1
    fi
    existing="$candidate"
done

if [ -n "$project_name" ]; then
    canon="$root/djinn.$project_name.nildata"
    if [ "$existing" = "$canon" ]; then
        note "project canon already present: $canon (kept)"
    else
        if [ -n "$existing" ] && { [ "$existing" != "$root/djinn.execute.nildata" ] ||
                ! write_canon execute | cmp -s - "$existing"; }; then
            fail "an existing project canon differs from the starter; keep or rename it manually: $existing"
            exit 1
        fi
        temporary="$(mktemp "$root/.djinn-canon.XXXXXXXX")" &&
            write_canon "$project_name" > "$temporary" &&
            chmod 644 "$temporary" &&
            ln -T -- "$temporary" "$canon" || { fail 'could not create project canon'; exit 1; }
        cleanup_setup
        temporary=""
        if [ -n "$existing" ] && ! rm -- "$existing"; then
            rm -- "$canon"
            fail 'could not retire the original starter canon'
            exit 1
        fi
        ok "project canon written: djinn.$project_name.nildata"
    fi
else
    note "no --name given; existing canon kept"
fi

# 8. Git runs pre-commit from the worktree root with the active index in
# its environment. Keep both intact, including during a partial commit.
if [ "$install_hook" = yes ]; then
    if [ ! -f "$exec_dir/djinn.an" ] || [ ! -x "$exec_dir/djinn.an" ]; then
        fail 'build .execute/djinn.an before installing the pre-commit hook'
        exit 1
    fi
    top="$(git -C "$root" rev-parse --show-toplevel 2>/dev/null)" || top=""
    if [ "$top" != "$root" ]; then
        fail 'install the hook at the root of a Git worktree'
        exit 1
    fi
    status=0
    git -C "$root" config --get core.hooksPath >/dev/null || status=$?
    if [ "$status" -ne 1 ]; then
        fail 'cannot install the default hook with a configured or unreadable core.hooksPath'
        exit 1
    fi
    hooks="$(git -C "$root" rev-parse --path-format=absolute --git-path hooks)" || exit 1
    if [ "$hooks" != "$root/.git/hooks" ] || [ -L "$root/.git" ] || [ -L "$hooks" ]; then
        fail 'refusing to install outside this checkout or through a symlink'
        exit 1
    fi
    mkdir -p -- "$hooks" || { fail 'cannot create Git hooks directory'; exit 1; }
    hook="$hooks/pre-commit"
    temporary="$(mktemp "$hooks/.djinn-pre-commit.XXXXXXXX")" || exit 1
    cat > "$temporary" <<'HOOK' || exit 1
#!/bin/sh
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
exec ./.execute/djinn.an audit --staged
HOOK
    # Publish the complete script atomically without replacing a file or symlink.
    if [ ! -L "$hook" ] && [ -f "$hook" ] && [ -x "$hook" ] && cmp -s "$temporary" "$hook"; then
        ok 'Djinn pre-commit hook already installed'
    elif chmod 755 "$temporary" && ln -T -- "$temporary" "$hook" 2>/dev/null; then
        ok 'installed Djinn pre-commit hook (audit --staged)'
    else
        fail 'could not install pre-commit without replacing an existing hook'
        exit 1
    fi
fi

ok 'runtime layout ready'
printf '\nNext: .execute/djinn.an inspect, then .execute/djinn.an build both\n\n'
exit 0

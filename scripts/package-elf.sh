#!/bin/sh
set -eu

usage() {
    cat <<'EOF'
Usage
  scripts/package-elf.sh [output-directory]
  scripts/package-elf.sh --check-sdk

Build a Linux x86-64 Antimatter package. The default output is
build/elf/antimatter-next. The output directory must be unused.
Use --check-sdk to check SDK paths and source declarations without building.

Install the locked renderer dependencies with npm ci before packaging.
The script builds the renderer unless ANTIMATTER_RENDERER_DIR points to
a prebuilt Vite output. Node reads the installed dependency licenses.

Use the pinned dependency builds or set NIL_SDK, NIL_COMPILER,
NIL_INTERPRETER, NIL_BUILDER, NIL_STD, NIL_WEB_ROOT, NIL_WEBVIEW_ROOT, or an absolute
NILWEBVIEW_PROVIDER. Set NIL_LICENSE for a separately installed SDK.
Build the native components with CMAKE_SKIP_RPATH=ON.
Set ANTIMATTER_V55_VENDOR to include verified Beholdd and HAG artifacts.
Supply the b12986 llama.cpp payload via ANTIMATTER_LLAMA_VULKAN_VENDOR
or the vendor directory's llama-vulkan subdirectory. ANTIMATTER_HAG_PAYLOAD
can supply HAG separately. Use absolute, canonical artifact directories.
Set ANTIMATTER_DOOM_RUNTIME to the absolute, canonical directory containing
the pinned Freedoom runtime, corresponding source, and notices.
Set ANTIMATTER_NODE_RUNTIME to the absolute, canonical extracted Node.js
22.11.0 Linux x64 distribution to include the standalone Code debugger runtime.
EOF
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

if [ "$#" -eq 1 ] && { [ "$1" = -h ] || [ "$1" = --help ]; }; then
    usage
    exit 0
fi
if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ -z "$1" ]; }; then
    usage >&2
    exit 2
fi

export LC_ALL=C
umask 022
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] || fail 'Packaging requires Linux x86-64.'

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
requested=${1:-"$root/build/elf/antimatter-next"}
name=$(basename -- "$requested")
case $name in
    .|..|/) fail 'Choose a name for the package output directory.' ;;
esac

sdk=${NIL_SDK:-"$root/build/nil-sdk"}
nil_web=${NIL_WEB_ROOT:-"$root/build/deps/nil-web"}
webview=${NIL_WEBVIEW_ROOT:-"$root/build/deps/nil-webview"}
if [ -z "${NIL_SDK:-}" ] && [ ! -d "$sdk" ]; then sdk="$root/../exec-nil-framework/sdk"; fi
if [ -z "${NIL_WEB_ROOT:-}" ] && [ ! -d "$nil_web" ]; then nil_web="$root/../exec-nil-framework-web"; fi
if [ -z "${NIL_WEBVIEW_ROOT:-}" ] && [ ! -d "$webview" ]; then webview="$root/../exec-nil-framework-webview"; fi

compiler=${NIL_COMPILER:-"$sdk/nilcompiler"}
interpreter=${NIL_INTERPRETER:-"$sdk/nilinterpreter"}
builder=${NIL_BUILDER:-"$sdk/nilbuild"}
if [ -z "${NIL_COMPILER:-}" ] && [ ! -f "$compiler" ]; then compiler="$sdk/bin/nilcompiler"; fi
if [ -z "${NIL_INTERPRETER:-}" ] && [ ! -f "$interpreter" ]; then interpreter="$sdk/bin/nilinterpreter"; fi
if [ -z "${NIL_BUILDER:-}" ] && [ ! -f "$builder" ]; then builder="$sdk/bin/nilbuild"; fi

stdlib=${NIL_STD:-"$sdk/nilstd"}
if [ -z "${NIL_STD:-}" ] && [ "$sdk" = "$root/build/nil-sdk" ]; then stdlib="$root/build/deps/nil/nilstd/src"; fi
if [ -d "$stdlib/src" ]; then stdlib="$stdlib/src"; fi
nil_license=${NIL_LICENSE:-"$stdlib/../../LICENSE"}
if [ -z "${NIL_LICENSE:-}" ] && [ ! -f "$nil_license" ]; then nil_license="$sdk/LICENSE"; fi

provider=${NILWEBVIEW_PROVIDER:-"$webview/build/native/libnilwebview.so"}
case $provider in
    /*) ;;
    *) fail 'NILWEBVIEW_PROVIDER must be an absolute library path.' ;;
esac
for executable in "$compiler" "$interpreter" "$builder"; do
    [ -f "$executable" ] && [ -x "$executable" ] || fail "NIL executable unavailable at $executable. Check NIL_SDK and binary overrides."
done
. "$root/scripts/sdk-preflight.sh"
antimatter_check_sdk_sources "$stdlib" "$nil_web" "$webview"
[ -f "$provider" ] || fail "WebView provider unavailable at $provider. Set NILWEBVIEW_PROVIDER to the built library."
provider_directory=$(dirname -- "$provider")
text_opener=$provider_directory/nilwebview-open-text
inspection=$provider_directory/preview-inspection/libnilwebview-preview-inspection.so
[ -x "$text_opener" ] || fail "Build nilwebview-open-text alongside the WebView provider at $provider"
[ -f "$root/scripts/instance.sh" ] || fail 'The Antimatter instance selector is missing.'
[ -f "$root/scripts/elf-launcher.sh" ] || fail 'The Antimatter ELF launcher is missing.'
[ -f "$nil_license" ] || fail "NIL license unavailable at $nil_license. Set NIL_LICENSE to the SDK's license file."
if [ "$requested" = --check-sdk ]; then
    printf '%s\n' 'SDK paths and required source declarations found. Run the Linux build to verify the native ABI and compile the application.'
    exit 0
fi
for tool in readelf ldd node; do
    command -v "$tool" >/dev/null 2>&1 || fail "Packaging requires $tool."
done

verify_elf() {
    elf=$1
    kind=$2
    header=$(readelf -hW "$elf") || fail "Cannot read the ELF header of $elf"
    printf '%s\n' "$header" | grep -Eq 'Class:[[:space:]]+ELF64$' &&
        printf '%s\n' "$header" | grep -Eq 'Data:.*little endian$' &&
        printf '%s\n' "$header" | grep -Eq 'Machine:[[:space:]]+Advanced Micro Devices X86-64$' ||
        fail "Expected a little-endian Linux x86-64 ELF at $elf"
    case $kind in
        executable)
            printf '%s\n' "$header" | grep -Eq 'Type:[[:space:]]+(EXEC|DYN).*Executable file' ||
                fail "Expected an ELF executable at $elf"
            ;;
        inspection)
            printf '%s\n' "$header" | grep -Eq 'Type:[[:space:]]+DYN.*Shared object file' ||
                fail "Expected an ELF shared library at $elf"
            readelf --dyn-syms -W "$elf" | grep -Eq 'FUNC[[:space:]]+GLOBAL[[:space:]]+DEFAULT[[:space:]]+[0-9]+[[:space:]]+webkit_web_process_extension_initialize$' ||
                fail "The Preview inspection library does not export its WebKit entry point"
            ;;
        provider)
            printf '%s\n' "$header" | grep -Eq 'Type:[[:space:]]+DYN.*Shared object file' ||
                fail "Expected an ELF shared library at $elf"
            symbols=$(readelf --dyn-syms -W "$elf") || fail "Cannot read the WebView ABI from $elf"
            for symbol in nilwebview_provider_v1_get_api nilwebview_provider_v1_select_folder \
                nilwebview_provider_v1_select_file nilwebview_provider_v1_configure_modal \
                nilwebview_provider_v1_configure_chrome nilwebview_provider_v1_window_bounds \
                nilwebview_provider_v1_window_control nilwebview_provider_v1_save_file \
                nilwebview_provider_v1_preview nilwebview_provider_v1_tray; do
                printf '%s\n' "$symbols" | grep -Eq "FUNC[[:space:]]+GLOBAL[[:space:]]+DEFAULT[[:space:]]+[0-9]+[[:space:]]+$symbol\$" ||
                    fail "The WebView provider does not export $symbol"
            done
            ;;
    esac
    dynamic=$(readelf -dW "$elf") || fail "Cannot read ELF dynamic dependencies from $elf"
    if printf '%s\n' "$dynamic" | grep -Eq '\((RPATH|RUNPATH)\)|\(NEEDED\).*\[[^]]*/'; then
        fail "$elf contains a library search path or a path-based dependency. Rebuild with CMAKE_SKIP_RPATH=ON and system library sonames."
    fi
    if ! libraries=$(env -u LD_LIBRARY_PATH -u LD_PRELOAD -u LD_AUDIT ldd -r "$elf" 2>&1) ||
       printf '%s\n' "$libraries" | grep -Eq 'not found|undefined symbol'; then
        printf '%s\n' "$libraries" >&2
        fail "Install the required Linux system libraries for $elf"
    fi
}

parent=$(dirname -- "$requested")
mkdir -p -- "$parent"
parent=$(CDPATH='' cd -- "$parent" && pwd -P)
destination=$parent/$name
if [ -e "$destination" ] || [ -L "$destination" ]; then fail "Package output already exists at $destination"; fi

stage=$(mktemp -d "$parent/.antimatter-package.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
content=$stage/share/antimatter
renderer=$content/renderer
mkdir -p -- "$stage/bin" "$stage/lib" "$stage/licenses/fonts" "$renderer"
install -m 0755 -- "$interpreter" "$stage/bin/nilinterpreter"
install -m 0755 -- "$builder" "$stage/bin/nilbuild"
install -m 0755 -- "$provider" "$stage/lib/libnilwebview.so"
if [ -f "$inspection" ]; then
    mkdir -p -- "$stage/lib/preview-inspection"
    installed_inspection=$stage/lib/preview-inspection/libnilwebview-preview-inspection.so
    install -m 0755 -- "$inspection" "$installed_inspection"
    verify_elf "$installed_inspection" inspection
fi
install -m 0755 -- "$text_opener" "$stage/bin/nilwebview-open-text"
install -m 0644 -- "$root/scripts/instance.sh" "$content/instance.sh"
install -m 0755 -- "$root/scripts/elf-launcher.sh" "$stage/antimatter"
install -m 0755 -- "$root/scripts/install-elf.sh" "$stage/install"
install -m 0755 -- "$root/scripts/apply-elf-update.sh" "$stage/bin/antimatter-apply-update"
install -m 0644 -- "$root/desktop/antimatter.png" "$content/icon.png"
install -m 0644 -- "$root/lambda/dimension/antimatter.nildata" "$content/antimatter.nildata"
node -p 'require(process.argv[1]).version' "$root/package.json" > "$content/release-version"
verify_elf "$stage/bin/nilinterpreter" executable
verify_elf "$stage/bin/nilbuild" executable
verify_elf "$stage/lib/libnilwebview.so" provider
verify_elf "$stage/bin/nilwebview-open-text" executable

package_beholdd() {
    component=$1
    payload=$2
    definitions=$root/vendor/$component
    target=$3
    node "$root/scripts/copy-pinned-runtime.mjs" "$payload" "$definitions/manifest.json" "$target" bin/beholdd
    verify_elf "$target/bin/beholdd" executable
    install -m 0644 -- "$definitions/manifest.json" "$target/manifest.json"
    mkdir -p -- "$stage/licenses/$component"
    install -m 0644 -- "$definitions/licenses/manifest.json" "$stage/licenses/$component/manifest.json"
    install -m 0644 -- "$definitions/licenses/THIRD_PARTY_LICENSES.txt" "$stage/licenses/$component/THIRD_PARTY_LICENSES.txt"
}

v55_vendor=${ANTIMATTER_V55_VENDOR:-}
hag_payload=${ANTIMATTER_HAG_PAYLOAD:-}
vulkan_payload=${ANTIMATTER_LLAMA_VULKAN_VENDOR:-}
if [ -n "$v55_vendor" ]; then
    package_beholdd beholdd "$v55_vendor/beholdd" "$stage/vendor/beholdd"
    hag_payload=${hag_payload:-"$v55_vendor/beholdd-hag"}
    vulkan_payload=${vulkan_payload:-"$v55_vendor/llama-vulkan"}
fi
if [ -n "$vulkan_payload" ]; then
    node "$root/scripts/package-llama-vulkan.mjs" "$vulkan_payload" \
        "$stage/vendor/llama-vulkan" "$stage/licenses/llama-vulkan"
fi
if [ -n "$hag_payload" ]; then
    package_beholdd beholdd-hag "$hag_payload" "$content/vendor/beholdd-hag"
    install -m 0644 -- "$root/scripts/hag-private-launch.sh" "$content/vendor/beholdd-hag/bin/hag-private-launch"
fi
if [ -n "${ANTIMATTER_DOOM_RUNTIME:-}" ]; then
    node "$root/scripts/package-doom.mjs" "$ANTIMATTER_DOOM_RUNTIME" "$content/vendor/doom"
fi
if [ -n "${ANTIMATTER_NODE_RUNTIME:-}" ]; then
    node_manifest=$root/vendor/nodejs/manifest.json
    node_destination=$stage/vendor/nodejs
    node "$root/scripts/copy-pinned-runtime.mjs" "$ANTIMATTER_NODE_RUNTIME" "$node_manifest" "$node_destination" bin/node
    verify_elf "$node_destination/bin/node" executable
    install -m 0644 -- "$node_manifest" "$node_destination/manifest.json"
    mkdir -p -- "$stage/licenses/nodejs"
    install -m 0644 -- "$node_destination/LICENSE" "$stage/licenses/nodejs/THIRD_PARTY_LICENSES.txt"
fi

"$compiler" --quiet --emit-binary-nil --no-bundle -I "$stdlib" -I "$nil_web/src" -I "$root/backend" \
    -o "$content/server.nil" "$root/backend/main.matrix"
"$compiler" --quiet --emit-binary-nil --no-bundle --sdk-path "$stdlib" -I "$webview/src" -I "$root/backend" \
    -o "$content/desktop.nil" "$root/desktop/main.matrix"
"$compiler" --quiet --emit-binary-nil --no-bundle -I "$stdlib" \
    -o "$content/elf-uninstall-releases.nil" "$root/scripts/elf-uninstall-releases.matrix"
for artifact in "$content/server.nil" "$content/desktop.nil" "$content/elf-uninstall-releases.nil"; do
    magic=$(od -An -N4 -tx1 -- "$artifact" | tr -d ' \n')
    [ "$magic" = 4e494c00 ] || fail "Expected a binary NIL artifact at $artifact"
done

if [ -n "${ANTIMATTER_RENDERER_DIR:-}" ]; then
    [ -d "$ANTIMATTER_RENDERER_DIR" ] || fail "Renderer directory unavailable at $ANTIMATTER_RENDERER_DIR"
    cp -R -- "$ANTIMATTER_RENDERER_DIR/." "$renderer"
else
    command -v npm >/dev/null 2>&1 || fail 'Building the renderer requires npm.'
    (cd -- "$root" && npm run build -- --outDir "$renderer")
fi
for page in index.html about.html avatar.html detached.html recovery.html; do
    [ -s "$renderer/$page" ] || fail "The built renderer is missing $page"
done
unexpected=$(find "$renderer" -mindepth 1 \( ! -type d ! -type f -o -name node_modules -o -name .git \
    -o -name package.json -o -name package-lock.json -o -name '*.map' -o -name '*.ts' -o -name '*.tsx' \
    -o -name '*.jsx' -o -name '*.ny' -o -name '*.matrix' \) -print -quit)
[ -z "$unexpected" ] || fail "Unexpected development file or symlink in renderer output at $unexpected"

install -m 0644 -- "$root/license" "$stage/licenses/Antimatter.txt"
install -m 0644 -- "$nil_license" "$stage/licenses/NIL.txt"
unicode_license="$stdlib/../../third_party/unicode/LICENSE"
if [ ! -f "$unicode_license" ]; then unicode_license="$sdk/LICENSE.Unicode"; fi
if [ -f "$unicode_license" ]; then
    install -m 0644 -- "$unicode_license" "$stage/licenses/Unicode.txt"
fi
qrcodegen_license="$stdlib/../../third_party/qrcodegen/LICENSE"
if [ -f "$qrcodegen_license" ]; then
    install -m 0644 -- "$qrcodegen_license" "$stage/licenses/qrcodegen.txt"
fi
install -m 0644 -- "$nil_web/LICENSE" "$stage/licenses/nil-web.txt"
install -m 0644 -- "$webview/LICENSE" "$stage/licenses/nil-webview.txt"
install -m 0644 -- "$root/vendor/displacer/LICENSE" "$stage/licenses/displacer.txt"
install -m 0644 -- "$root/renderer/src/assets/fonts/OFL.txt" "$stage/licenses/fonts/USSR-Stencil.txt"
install -m 0644 -- "$root/renderer/src/assets/fonts/CC0-1.0.txt" "$stage/licenses/fonts/C64-Keyboard.txt"
node - "$root" "$stage/licenses/renderer" <<'JS'
const { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync } = require('node:fs');
const { join } = require('node:path');
const [root, destination] = process.argv.slice(2);
const { packages } = JSON.parse(readFileSync(join(root, 'package-lock.json'), 'utf8'));

for (const [dependency, info] of Object.entries(packages)) {
    if (!dependency || info.dev || info.link) continue;
    const source = join(root, dependency);
    if (info.optional && !existsSync(source)) continue;
    if (!existsSync(source)) throw new Error(`Run npm ci to install renderer dependency ${dependency}`);
    const files = readdirSync(source, { withFileTypes: true }).filter(
        file => file.isFile() && /^(LICENSE|LICENCE|NOTICE|COPYING|COPYRIGHT)([._-]|$)/i.test(file.name),
    );
    if (!files.length) throw new Error(`License file missing for renderer dependency ${dependency}`);
    const packageName = dependency.split('node_modules/').at(-1).replace('/', '__');
    const folder = join(destination, `${packageName}@${info.version}`);
    mkdirSync(folder, { recursive: true });
    for (const file of files) copyFileSync(join(source, file.name), join(folder, file.name));
}
JS

chmod 0755 -- "$stage"
# GNU mv keeps a competing package intact even if it appeared during this build.
if ! publication=$(mv -nT -- "$stage" "$destination" 2>&1); then
    if [ -e "$destination" ] || [ -L "$destination" ]; then fail "Package output already exists at $destination"; fi
    fail "$publication"
fi
[ ! -d "$stage" ] || fail "Package output already exists at $destination"
trap - EXIT HUP INT TERM
printf '%s\n' "$destination"

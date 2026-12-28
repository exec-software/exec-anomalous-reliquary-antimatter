# Copyright (C) 2008 - 2026 Execute Software. All rights reserved.
# SPDX-License-Identifier: MIT
# Shared by the browser server, desktop launcher and Linux packager.
# A selected SDK and its standard library must describe the same build.
antimatter_sibling() {
    if [ -d "$1/../exec-nilf$2" ] || [ ! -d "$1/../exec-nil-framework$2" ]; then
        printf '%s\n' "$1/../exec-nilf$2"
    else
        printf '%s\n' "$1/../exec-nil-framework$2"
    fi
}

# Follow the framework's VERSION. Other releases can share this cache.
antimatter_checkout_sdk() (
    if [ -f "$1/VERSION" ] && [ ! -L "$1/VERSION" ]; then
        release=$(head -c 257 -- "$1/VERSION")
        case "$release" in *[!0-9.]*) release="" ;; esac
        if [ "${#release}" -lt 256 ] && printf '%s' "$release" | grep -Eq '^[0-9]+[.][0-9]+[.][0-9]+$'; then
            for prefix in nilf-v nil-framework-v; do
                candidate="$1/.execute/djinn-void/packages/$prefix$release"
                if [ -f "$candidate/nilcompiler" ] && [ -x "$candidate/nilcompiler" ] &&
                        [ -f "$candidate/nilinterpreter" ] && [ -x "$candidate/nilinterpreter" ] &&
                        [ -f "$candidate/nilbuild" ] && [ -x "$candidate/nilbuild" ] &&
                        [ -f "$candidate/nilstd/prelude.ny" ]; then
                    printf '%s\n' "$candidate"
                    return
                fi
            done
        fi
    fi
    if [ -f "$1/sdk/nilcompiler" ] || [ -f "$1/sdk/bin/nilcompiler" ]; then
        printf '%s\n' "$1/sdk"
    else
        printf '%s\n' "$1"
    fi
)

antimatter_sdk_paths() {
    sdk=${NIL_SDK:-"$1/build/nil-sdk"}
    nil_web=${NIL_WEB_ROOT:-"$1/build/deps/nil-web"}
    webview=${NIL_WEBVIEW_ROOT:-"$1/build/deps/nil-webview"}
    if [ -z "${NIL_WEB_ROOT:-}" ] && [ ! -d "$nil_web" ]; then nil_web=$(antimatter_sibling "$1" -web); fi
    if [ -z "${NIL_WEBVIEW_ROOT:-}" ] && [ ! -d "$webview" ]; then webview=$(antimatter_sibling "$1" -webview); fi
    if [ -z "${NIL_SDK:-}" ] && [ ! -d "$sdk" ]; then
        sdk=$(antimatter_checkout_sdk "$(antimatter_sibling "$1" "")")
    fi

    # A framework checkout has *directories* named nilcompiler and nilbuild.
    sdk_bin=$sdk
    if [ ! -f "$sdk/nilcompiler" ]; then
        sdk_bin=$sdk/bin
        if [ -f "$sdk/build/bin/nilcompiler" ]; then
            sdk_bin=$sdk/build/bin
        elif [ -f "$sdk/.execute/djinn-void/cmake/bin/nilcompiler" ]; then
            sdk_bin=$sdk/.execute/djinn-void/cmake/bin
        elif [ -f "$sdk/build/cmake/bin/nilcompiler" ]; then
            sdk_bin=$sdk/build/cmake/bin
        fi
    fi
    compiler=${NIL_COMPILER:-"$sdk_bin/nilcompiler"}
    interpreter=${NIL_INTERPRETER:-"$sdk_bin/nilinterpreter"}
    builder=${NIL_BUILDER:-"$sdk_bin/nilbuild"}

    stdlib=${NIL_STD:-"$sdk/nilstd"}
    if [ -z "${NIL_STD:-}" ]; then
        if [ "$sdk" = "$1/build/nil-sdk" ]; then
            stdlib="$1/build/deps/nil/nilstd/src"
        elif [ "${sdk##*/}" = build ] && [ ! -d "$stdlib" ] && [ -d "$sdk/../nilstd" ]; then
            stdlib="$sdk/../nilstd"
        fi
    fi
    if [ -d "$stdlib/src" ]; then stdlib=$stdlib/src; fi
    if [ ! -f "$stdlib/prelude.ny" ]; then
        case "$stdlib" in
            */nilstd/src) framework_root=${stdlib%/nilstd/src} ;;
            */nilstd) framework_root=${stdlib%/nilstd} ;;
            *) return 0 ;;
        esac
        if [ -f "$framework_root/nilf.units.json" ]; then
            printf 'NIL standard library missing in %s. Run git submodule update --init --recursive in the framework checkout.\n' "$framework_root" >&2
            return 1
        fi
    fi
}

# Browser development needs only NIL and NIL Web. Packaging also needs WebView.
antimatter_check_sdk_sources() (
    missing=0
    check_source() {
        setting=$1
        source_path=$2
        shift 2
        if [ ! -f "$source_path" ] || [ ! -r "$source_path" ]; then
            printf '%s needs a readable %s\n' "$setting" "$source_path" >&2
            missing=1
            return
        fi
        for api do
            case $source_path in
                *.ny) declaration="pub[[:space:]]+fn[[:space:]]+$api[[:space:]]*[(]" ;;
                *.matrix) declaration="public[[:space:]]+$api[[:space:]]+receives([[:space:]]|$)" ;;
            esac
            if ! grep -Eq "^[[:space:]]*$declaration" "$source_path"; then
                printf '%s lacks %s in %s\n' "$setting" "$api" "$source_path" >&2
                missing=1
            fi
        done
    }

    check_source NIL_STD "$1/io/file.ny" read_versioned_rooted_snapshot replace_verified_rooted_snapshot \
        is_executable create_verified_rooted_tree create_verified_rooted_file probe_verified_rooted_path \
        remove_verified_rooted_entry read_verified_rooted_snapshot_with_permissions read_regular_stream \
        directory_names_bounded filesystem_space read_symbolic_link
    check_source NIL_STD "$1/net/socket.ny" resolve_async begin_tls listen_private_unix
    check_source NIL_STD "$1/security/keyring.ny"
    check_source NIL_STD "$1/security/base64.ny" decode_base64_bytes
    check_source NIL_STD "$1/process/process.ny" start_duplex_verified start_detached_verified start_background_verified
    check_source NIL_STD "$1/text/string_utils.ny" to_bytes prefix_utf16 decode_utf8
    check_source NIL_STD "$1/datetime/std_time.ny" format_utc_iso8601 parse_iso8601_timestamp
    check_source NIL_STD "$1/nildata/nildata.ny" array_items
    check_source NIL_STD "$1/image/raster.ny" inspect_png_jpeg
    check_source NIL_WEB_ROOT "$2/src/nilweb/http/client.matrix" start-https-client \
        start-https-client-bounded start-https-client-at-addresses
    check_source NIL_WEB_ROOT "$2/src/nilweb/http/response_framing.matrix"
    check_source NIL_WEB_ROOT "$2/src/nilweb/http/sse.matrix"
    check_source NIL_WEB_ROOT "$2/src/nilweb/server/engine.matrix" allow-large-post allow-large-post-segment
    if [ "$#" -eq 3 ]; then
        check_source NIL_WEBVIEW_ROOT "$3/src/nilwebview/window_control.matrix" set-minimum-window-size
        for module in folder preview tray; do
            check_source NIL_WEBVIEW_ROOT "$3/src/nilwebview/$module.matrix"
        done
    fi
    if [ "$missing" -ne 0 ]; then
        printf '%s\n' 'Set the listed variables to compatible application sources with a matching NIL_SDK. See docs/guide.md#sdk-prerequisites.' >&2
        exit 1
    fi
)

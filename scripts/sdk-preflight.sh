# Sourced after the caller has resolved its SDK layout and overrides.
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
        directory_names filesystem_space read_symbolic_link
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
        for module in folder window_control preview tray; do
            check_source NIL_WEBVIEW_ROOT "$3/src/nilwebview/$module.matrix"
        done
    fi
    if [ "$missing" -ne 0 ]; then
        printf '%s\n' 'Set the listed variables to compatible application sources with a matching NIL_SDK. See docs/guide.md#sdk-prerequisites.' >&2
        exit 1
    fi
)

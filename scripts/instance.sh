# Sourced by both development launchers and the standalone ELF launcher.
# Resolve these before either process starts. A child launcher or managed
# restart inherits both selections, so a profile suffix is applied only once.
antimatter_instance_configure() {
    if [ "${ANTIMATTER_INSTANCE+x}" = x ]; then
        # Trim surrounding whitespace without evaluating the name as a pattern.
        instance_name=${ANTIMATTER_INSTANCE#"${ANTIMATTER_INSTANCE%%[![:space:]]*}"}
        instance_name=${instance_name%"${instance_name##*[![:space:]]}"}
        case $instance_name in
            ''|-*|*[!abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-]*) instance_name= ;;
        esac
        if [ -z "$instance_name" ] || [ "${#instance_name}" -gt 32 ]; then
            printf '%s\n' 'ANTIMATTER_INSTANCE must be 1 to 32 ASCII letters, digits or hyphens and start with a letter or digit.' >&2
            exit 2
        fi
        # The managed installer already owns this sibling of the default profile.
        if [ "$instance_name" = install ] && [ -z "${ANTIMATTER_STATE_DIR:-}" ]; then
            printf '%s\n' 'ANTIMATTER_INSTANCE=install is reserved for the managed installation. Choose another name or set ANTIMATTER_STATE_DIR.' >&2
            exit 2
        fi
        ANTIMATTER_INSTANCE=$instance_name
        export ANTIMATTER_INSTANCE
    fi

    if [ -z "${ANTIMATTER_PORT:-}" ]; then
        if [ -n "${ANTIMATTER_INSTANCE:-}" ]; then
            # POSIX cksum maps a name consistently across launchers and restarts.
            # Avoid the normal port and the default Linux ephemeral range.
            instance_sum=$(printf '%s' "$ANTIMATTER_INSTANCE" | cksum)
            ANTIMATTER_PORT=$((16384 + ${instance_sum%% *} % 16384))
        else
            ANTIMATTER_PORT=47155
        fi
    fi
    case $ANTIMATTER_PORT in
        ''|0*|*[!0123456789]*) port=invalid ;;
        *) port=$ANTIMATTER_PORT ;;
    esac
    if [ "$port" = invalid ] || [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ]; then
        printf '%s\n' 'ANTIMATTER_PORT must be a decimal port from 1 to 65535.' >&2
        exit 2
    fi
    export ANTIMATTER_PORT
}

antimatter_instance_profile() {
    if [ -z "${ANTIMATTER_STATE_DIR:-}" ]; then
        if [ -n "${1:-}" ]; then
            # Smoke launches get a disposable profile under their own session.
            ANTIMATTER_STATE_DIR=$1/profile
        else
            instance_data=${XDG_DATA_HOME:-${HOME:+$HOME/.local/share}}
            if [ -z "$instance_data" ]; then
                printf '%s\n' 'Set HOME, XDG_DATA_HOME, or ANTIMATTER_STATE_DIR before starting Antimatter.' >&2
                exit 2
            fi
            ANTIMATTER_STATE_DIR=$instance_data/antimatter-next${ANTIMATTER_INSTANCE:+-$ANTIMATTER_INSTANCE}
        fi
    fi
    export ANTIMATTER_STATE_DIR
}

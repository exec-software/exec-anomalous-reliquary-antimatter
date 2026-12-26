#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

usage() {
    printf '%s\n' 'Usage: ./install [--bundle DIRECTORY | --uninstall]' \
        'Install or remove the managed Linux x86-64 bundle for the current user.'
}

uninstall=no
case $#:${1:-} in
    1:--help) usage; exit ;;
    1:--uninstall) uninstall=yes ;;
    0:) ;;
    2:--bundle) [[ $2 == /* ]] || { usage >&2; exit 1; } ;;
    *) usage >&2; exit 1 ;;
esac
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || fail 'Antimatter Next requires Linux x86-64.'
for command in cmp find flock install readlink sha256sum sort stat xargs; do
    command -v "$command" >/dev/null || fail "Installation requires $command."
done

bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || fail 'The bundle directory is unavailable.'
if [[ $# == 2 ]]; then
    bundle=$(CDPATH='' cd -- "$2" && pwd -P) || fail 'The bundle directory is unavailable.'
fi

complete_bundle() {
    local directory=$1 programs=$1/share/antimatter
    [[ -x $directory/antimatter && -x $directory/bin/nilinterpreter && -s $programs/server.nil &&
       -s $programs/desktop.nil && -s $programs/renderer/index.html && -s $programs/icon.png &&
       -s $directory/lib/libnilwebview.so ]]
}

if [[ $uninstall == no ]]; then
    complete_bundle "$bundle" || fail 'Extract the complete Antimatter Next package before installing.'
    unexpected=$(find "$bundle" -mindepth 1 ! -type d ! -type f -print -quit)
    [[ -z $unexpected ]] || fail "Unexpected entry in the bundle at $unexpected."
fi

data_home=${XDG_DATA_HOME:-${HOME:+$HOME/.local/share}}
bin_home=${XDG_BIN_HOME:-${HOME:+$HOME/.local/bin}}
for location in "$data_home" "$bin_home"; do
    [[ $location == /* && $location != / && $location != *[[:cntrl:]]* ]] || fail 'Use absolute XDG installation paths.'
done
if [[ $uninstall == no ]]; then
    mkdir -p -- "$data_home" "$bin_home"
elif [[ ! -d $data_home ]]; then
    printf '%s\n' 'Antimatter Next is not installed.'
    exit
fi
data_home=$(CDPATH='' cd -- "$data_home" && pwd -P)
if [[ -d $bin_home ]]; then bin_home=$(CDPATH='' cd -- "$bin_home" && pwd -P); fi
application_dir=$data_home/applications
root=$data_home/antimatter-next-install
[[ ! -L $root ]] || fail "The installation path is a symbolic link at $root."
if [[ $uninstall == no ]]; then
    [[ $root != "$bundle" && $root != "$bundle/"* ]] || fail 'Extract the package outside its installation directory.'
    mkdir -p -- "$application_dir" "$root"
elif [[ ! -d $root ]]; then
    [[ ! -e $root ]] || fail "Another file occupies $root."
    printf '%s\n' 'Antimatter Next is not installed.'
    exit
fi
[[ -O $root && $(stat -c '%a' -- "$root") == 700 ]] || fail "The installation directory requires owner-only access at $root."

safe_lock() {
    local path=$1
    [[ ! -e $path && ! -L $path ]] ||
        [[ -f $path && ! -L $path && -O $path && $(stat -c '%a:%h' -- "$path") == 600:1 ]] ||
        fail "The installation lock is unsafe at $path."
}
safe_lock "$root/.install.lock"
exec 9>>"$root/.install.lock"
flock -n 9 || fail 'Another Antimatter Next installation or removal is in progress.'

releases=$root/releases
[[ ! -L $releases ]] || fail "The releases path is a symbolic link at $releases."
if [[ $uninstall == no ]]; then mkdir -p -- "$releases"; fi
current=$root/current
current_digest=
if [[ -e $current || -L $current ]]; then
    [[ -L $current && $(readlink -- "$current") =~ ^releases/([a-f0-9]{64})$ ]] ||
        fail "Another file occupies $current."
    current_digest=${BASH_REMATCH[1]}
fi

marker='# Managed by the Antimatter Next standalone installer.'
launcher=$bin_home/antimatter-next
desktop=$application_dir/co.antimatter.next.desktop

owned_destination() {
    local path=$1 line=$2
    if [[ -e $path || -L $path ]]; then
        [[ -f $path && ! -L $path && -O $path && $(sed -n "${line}p;${line}q" -- "$path") == "$marker" ]] ||
            fail "Another file occupies $path."
    fi
}

fingerprint() {
    (
        cd -- "$1"
        [[ -z $(find . -mindepth 1 ! -type d ! -type f -print -quit) ]] || exit 1
        find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum -- | sha256sum
    )
}
write_launcher() {
    printf '%s\n' '#!/usr/bin/env bash' "$marker"
    printf 'exec %q "$@"\n' "$current/antimatter"
}

desktop_escape() {
    local value=$1
    value=${value//\\/\\\\}
    value=${value//\"/\\\"}
    value=${value//\$/\\\$}
    value=${value//\`/\\\`}
    value=${value//%/%%}
    # Escape the resulting backslashes for the desktop entry string layer.
    value=${value//\\/\\\\}
    printf '%s' "$value"
}

write_desktop() {
    cat <<EOF
$marker
[Desktop Entry]
Version=1.0
Type=Application
Name=Antimatter Next
Comment=Multi-model AI coding assistant
Exec=/usr/bin/env "$(desktop_escape "$launcher")"
Icon=${current//\\/\\\\}/share/antimatter/icon.png
Terminal=false
Categories=Development;IDE;
StartupNotify=true
EOF
    if [[ ${1:-} != legacy ]]; then printf '%s\n' 'StartupWMClass=co.antimatter.next'; fi
}

managed_release_identity() {
    local path=$1 digest=${1##*/} identity summary
    [[ $digest =~ ^[a-f0-9]{64}$ && -d $path && ! -L $path && -O $path ]] || return 1
    identity=$(stat -c '%d:%i' -- "$path") || return 1
    complete_bundle "$path" || return 1
    summary=$(fingerprint "$path") || return 1
    [[ ${summary%% *} == "$digest" && $(stat -c '%d:%i' -- "$path") == "$identity" ]] || return 1
    printf '%s\n' "$identity"
}

uninstall_managed() {
    local executable process release revision fd index records encoded mount releases_identity
    local interpreter=$bundle/bin/nilinterpreter worker=$bundle/share/antimatter/elf-uninstall-releases.nil
    local -a removal=() pinned=()
    command -v findmnt >/dev/null || fail 'Removal requires findmnt to check for mounted paths.'
    [[ -x $interpreter && -f $worker && ! -L $worker ]] || fail 'Use an extracted Antimatter Next bundle that includes the uninstaller.'
    [[ ! -L $application_dir ]] || fail "The desktop registration directory is a symbolic link at $application_dir."
    safe_lock "$root/.launch.lock"
    exec 8>>"$root/.launch.lock"
    flock -n 8 || fail 'Quit the installed Antimatter Next before uninstalling.'
    # Older standalone launchers do not hold the launch lock.
    for process in /proc/[0-9]*/exe; do
        [[ -O ${process%/exe} ]] || continue
        executable=$(readlink -- "$process" 2>/dev/null) || continue
        [[ $executable != "$releases/"* ]] || fail 'Quit the installed Antimatter Next before uninstalling.'
    done
    if [[ -n $current_digest && ( ! -d $releases || ! -O $releases ) ]]; then
        fail "The managed releases directory is unavailable at $releases."
    fi
    if [[ -d $releases ]]; then
        [[ -O $releases && $(stat -c '%a' -- "$releases") == 700 ]] || fail "The releases directory is unsafe at $releases."
        releases_identity=$(stat -c '%d:%i' -- "$releases") || fail "Could not verify the releases directory at $releases."
        records=$(findmnt --kernel --noheadings --raw --output TARGET) || fail 'Could not inspect Linux mount points.'
        while IFS= read -r encoded; do
            printf -v mount '%b' "$encoded"
            [[ $mount != "$releases" && $mount != "$releases/"* ]] || fail "A mounted path occupies $mount."
        done <<< "$records"
        for release in "$releases"/*; do
            [[ -e $release || -L $release ]] || continue
            if ! revision=$(managed_release_identity "$release"); then
                printf 'Keeping unverified release entry %s\n' "$release" >&2
                continue
            fi
            [[ ${release##*/} == "$current_digest" ]] && pinned=("${release##*/}" "$revision") || removal+=("${release##*/}" "$revision")
        done
    fi
    if [[ -n $current_digest && ${#pinned[@]} == 0 ]]; then
        fail 'The active Antimatter Next release changed. Its desktop registration was preserved.'
    fi
    removal+=("${pinned[@]}")
    # Existing installations may have a mode 0755 release directory inside
    # their private install root. Tighten the held inode for the rooted remover.
    for ((index=0; index<${#removal[@]}; index+=2)); do
        release=$releases/${removal[index]}
        revision=${removal[index+1]}
        [[ ! -L $releases && $(stat -c '%d:%i' -- "$releases") == "$releases_identity" && -d $release && ! -L $release ]] ||
            fail "The verified release changed at $release."
        exec {fd}<"$release" || fail "Could not open the verified release at $release."
        [[ $(stat -Lc '%d:%i' -- "/proc/$$/fd/$fd") == "$revision" ]] || fail "The verified release changed at $release."
        chmod 0700 -- "/proc/$$/fd/$fd" || fail "Could not protect the verified release at $release."
        exec {fd}<&-
    done
    if (( ${#removal[@]} )); then
        "$interpreter" --no-ai --memory-mode=safe "$worker" -- "$releases" "$releases_identity" "${removal[@]}" ||
            fail 'Some verified releases could not be removed. Run the uninstaller from the extracted bundle to retry.'
    fi
    if [[ -n $current_digest && -L $current && $(readlink -- "$current") == "releases/$current_digest" ]]; then
        rm -- "$current"
    fi
    if [[ -f $launcher && ! -L $launcher && -O $launcher ]] &&
        { cmp -s "$launcher" <(write_launcher) || cmp -s "$launcher" <(LC_ALL=C write_launcher) ||
          cmp -s "$launcher" <(LC_ALL=C.UTF-8 write_launcher); }; then
        rm -- "$launcher"
    elif [[ -e $launcher || -L $launcher ]]; then
        printf 'Keeping changed command %s\n' "$launcher" >&2
    fi
    if [[ -f $desktop && ! -L $desktop && -O $desktop ]] &&
        { cmp -s "$desktop" <(write_desktop) || cmp -s "$desktop" <(write_desktop legacy); }; then
        rm -- "$desktop"
    elif [[ -e $desktop || -L $desktop ]]; then
        printf 'Keeping changed desktop registration %s\n' "$desktop" >&2
    fi
    printf '%s\n' 'Removed the managed Antimatter Next installation. Your profile, workspaces, and models were preserved.'
}

if [[ $uninstall == yes ]]; then
    uninstall_managed
    exit
fi

owned_destination "$launcher" 2
owned_destination "$desktop" 1
summary=$(fingerprint "$bundle")
digest=${summary%% *}
release=$releases/$digest
stage=$(mktemp -d "$root/.install.XXXXXXXX")
launcher_tmp=
desktop_tmp=
cleanup() {
    [[ -z $launcher_tmp ]] || rm -f -- "$launcher_tmp"
    [[ -z $desktop_tmp ]] || rm -f -- "$desktop_tmp"
    rm -rf -- "$stage"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ! -e $release && ! -L $release ]]; then
    mkdir -- "$stage/release"
    cp -a -- "$bundle/." "$stage/release/"
    [[ $(fingerprint "$stage/release") == "$summary" ]] || fail 'The package changed during installation.'
    chmod 0700 -- "$stage/release"
    mv -nT -- "$stage/release" "$release"
fi
[[ -d $release && ! -L $release && $(fingerprint "$release") == "$summary" ]] ||
    fail "The installed release differs from the supplied package at $release."

launcher_tmp=$(mktemp "$bin_home/.antimatter-next.XXXXXXXX")
write_launcher > "$launcher_tmp"
chmod 0755 -- "$launcher_tmp"

desktop_tmp=$(mktemp "$application_dir/.antimatter-next.XXXXXXXX")
write_desktop > "$desktop_tmp"
chmod 0644 -- "$desktop_tmp"

ln -s -- "releases/$digest" "$stage/current"
owned_destination "$launcher" 2
owned_destination "$desktop" 1
mv -fT -- "$stage/current" "$current"
if ! cmp -s -- "$launcher_tmp" "$launcher"; then mv -fT -- "$launcher_tmp" "$launcher"; fi
if ! cmp -s -- "$desktop_tmp" "$desktop"; then mv -fT -- "$desktop_tmp" "$desktop"; fi
printf 'Installed Antimatter Next at %s\n' "$launcher"

#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export LC_ALL=C
unset TAR_OPTIONS GZIP GZIP_OPT

archive_limit=268435456
expanded_limit=1073741824
entry_limit=16384
bundle_root=antimatter-next

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[[ $# == 3 || $# == 4 ]] || fail 'Usage: antimatter-apply-update ABSOLUTE_ARCHIVE SHA256 BYTES [EXPECTED_VERSION]'
archive=$1
digest=$2
expected=$3
expected_version=${4:-}
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || fail 'Antimatter Next requires Linux x86-64.'
[[ $archive == /* && $archive != *[[:cntrl:]]* &&
   $digest =~ ^[a-f0-9]{64}$ && $expected =~ ^[1-9][0-9]{0,8}$ && $expected -le $archive_limit ]] ||
    fail 'The verified update descriptor has an invalid path, checksum, or size.'
if [[ $# == 4 ]]; then
    expected_version=${expected_version#v}
    [[ -n $expected_version && ${#expected_version} -le 128 && $expected_version != *[[:space:][:cntrl:]]* ]] ||
        fail 'The verified update descriptor has an invalid version.'
fi
for command in awk cmp dd gzip head mkdir mktemp od sha256sum stat tar tr; do
    command -v "$command" >/dev/null || fail "Applying an update requires $command."
done
tar --version | awk 'NR == 1 { valid = ($0 ~ /^tar \(GNU tar\)/) } END { exit !valid }' ||
    fail 'Applying an update requires GNU tar.'

installed=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
installer=$installed/install
[[ -f $installer && ! -L $installer && -x $installer ]] || fail 'The current bundle installer is unavailable.'
[[ -f $archive && ! -L $archive && -O $archive ]] || fail 'The update archive is not an owned regular file.'
metadata=$(stat -c '%a %h %s' -- "$archive") || fail 'Could not check the update archive.'
[[ $metadata == "600 1 $expected" || $metadata == "400 1 $expected" ]] ||
    fail 'The update archive must be private and match the verified size.'

stage_parent=$(CDPATH='' cd -- "${TMPDIR:-/tmp}" && pwd -P) || fail 'The update temporary directory is unavailable.'
stage_mode=$(stat -c '%a' -- "$stage_parent") || fail 'Could not check the update temporary directory.'
[[ $stage_mode =~ ^[0-7]{3,4}$ ]] || fail 'Could not check the update temporary directory.'
if (( (8#$stage_mode & 0022) != 0 )) && [[ ! -k $stage_parent ]]; then
    fail 'Use a private or sticky update temporary directory.'
fi
stage=$(mktemp -d "$stage_parent/antimatter-update.XXXXXXXX") || fail 'Could not create private update staging.'
cleanup() { rm -rf -- "$stage"; }
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Open the source without following a symlink. A private, checked copy pins
# the bytes shared by the gzip, tar listing, and extraction passes.
compressed=$stage/package.tar.gz
if ! dd if="$archive" of="$compressed" bs=1M iflag=nofollow,nonblock,count_bytes \
    count="$((expected + 1))" status=none 2>/dev/null; then
    fail 'Could not copy the verified update archive.'
fi
[[ $(stat -c '%s' -- "$compressed") == "$expected" ]] || fail 'The update archive size changed.'
checksum=$(sha256sum -- "$compressed") || fail 'Could not verify the update archive.'
[[ ${checksum%% *} == "$digest" ]] || fail 'The update archive checksum did not match.'

tarfile=$stage/package.tar
if ! gzip -dc -- "$compressed" | head -c "$((expanded_limit + 1))" > "$tarfile"; then
    fail 'The update is not valid gzip or exceeds the expanded size limit.'
fi
[[ $(stat -c '%s' -- "$tarfile") -le $expanded_limit ]] || fail 'The update exceeds the expanded size limit.'
rm -- "$compressed"

# Restrict GNU tar's C-locale verbose listing to its unambiguous six-column
# form. The escape quoting mode cannot hide an arbitrary path in that grammar.
# Include entries after a zero block in both passes, so concatenated members
# cannot bypass the duplicate or path/type checks.
if ! tar --list --verbose --block-number --numeric-owner --utc --absolute-names --quoting-style=escape --ignore-zeros \
    --file="$tarfile" 2>"$stage/list-errors" |
    awk -v root="$bundle_root" -v maximum="$expanded_limit" -v entries="$entry_limit" '
        function reject() { bad = 1; exit 1 }
        /^block [0-9]+: \*\* (Block of NULs|End of File) \*\*$/ { next }
        {
            if ($0 !~ /^block [0-9]+: /) reject()
            block = $2 + 0
            if (block * 512 >= maximum) reject()
            sub(/^block [0-9]+: /, "")
            if (++count > entries || NF != 6 || length($1) != 10 || $1 !~ /^[-d]rw[x-][rwx-]+$/ ||
                $2 !~ /^[0-9]+\/[0-9]+$/ || $3 !~ /^[0-9]+$/ ||
                $4 !~ /^[0-9]+-[0-9]+-[0-9]+$/ || $5 !~ /^[0-9]+:[0-9]+$/) reject()
            type = substr($1, 1, 1)
            if (type == "d" && (substr($1, 4, 1) != "x" || $3 + 0 != 0)) reject()
            total += $3 + 0
            if ($3 + 0 > maximum || total > maximum) reject()
            path = $6
            if (type == "d") sub(/\/$/, "", path)
            if (length(path) > 1024 || path !~ /^[A-Za-z0-9._@+\/-]+$/) reject()
            count_parts = split(path, parts, "/")
            if (parts[1] != root || (count_parts == 1 && type != "d") || path in seen) reject()
            for (i = 1; i <= count_parts; i++)
                if (parts[i] == "" || parts[i] == "." || parts[i] == "..") reject()
            seen[path] = type
            printf "%d %s\n", block, type
        }
        END {
            if (bad || seen[root] != "d") exit 1
            for (entry in seen) {
                parent = entry
                while (sub(/\/[^/]+$/, "", parent))
                    if ((parent in seen) && seen[parent] == "-") exit 1
            }
        }
    ' >"$stage/members"; then
    fail 'The update archive contains an invalid, duplicate, or unsupported member.'
fi
[[ ! -s $stage/list-errors ]] || fail 'GNU tar could not validate the update archive.'

# GNU lists sparse files and incremental dump directories as ordinary file
# kinds. Check the actual typeflag at each effective header before extraction.
# With GNU long names the listing points to the preceding name header.
while read -r block type; do
    offset=$((block * 512))
    flag=$(od -An -t u1 -j "$((offset + 156))" -N 1 -- "$tarfile") || fail 'Could not read the update tar header.'
    if ((flag == 76)); then
        name_size=$(dd if="$tarfile" bs=512 iflag=skip_bytes,count_bytes \
            skip="$((offset + 124))" count=12 status=none | tr -d '\000 ')
        [[ $name_size =~ ^[0-7]{1,11}$ ]] && ((8#$name_size > 0 && 8#$name_size <= 1025)) ||
            fail 'The update has invalid GNU long-name metadata.'
        offset=$((offset + 512 + ((8#$name_size + 511) / 512) * 512))
        flag=$(od -An -t u1 -j "$((offset + 156))" -N 1 -- "$tarfile") || fail 'Could not read the update tar header.'
    fi
    [[ -n $flag ]] || fail 'The update has a missing tar member header.'
    if [[ $type == d ]]; then
        ((flag == 53)) || fail 'The update archive contains an unsupported directory member.'
    else
        ((flag == 48 || flag == 0)) || fail 'The update archive contains an unsupported file member.'
    fi
done <"$stage/members"

mkdir -- "$stage/extracted"
if ! tar --extract --file="$tarfile" --directory="$stage/extracted" --ignore-zeros --keep-old-files \
    --no-same-owner --no-same-permissions --no-xattrs --no-acls --no-selinux 2>"$stage/extract-errors" ||
    [[ -s $stage/extract-errors ]]; then
    fail 'Could not safely extract the update archive.'
fi
rm -- "$tarfile"

bundle=$stage/extracted/$bundle_root
programs=$bundle/share/antimatter
[[ -x $bundle/antimatter && -x $bundle/install && -x $bundle/bin/nilinterpreter && -x $bundle/bin/nilbuild &&
   -s $bundle/lib/libnilwebview.so && -s $programs/icon.png ]] || fail 'The update bundle is incomplete.'
magic() { od -An -v -t x1 -j "$2" -N "$3" -- "$1" | tr -d ' \n'; }
for binary in "$bundle/bin/nilinterpreter" "$bundle/bin/nilbuild" "$bundle/lib/libnilwebview.so"; do
    [[ $(magic "$binary" 0 7) == 7f454c46020101 && $(magic "$binary" 18 2) == 3e00 ]] ||
        fail 'The update contains an invalid Linux x86-64 ELF file.'
done
for program in "$programs/server.nil" "$programs/desktop.nil"; do
    [[ -s $program && $(magic "$program" 0 4) == 4e494c00 ]] || fail 'The update contains an invalid NIL program.'
done
for page in index.html about.html avatar.html detached.html recovery.html; do
    [[ -s $programs/renderer/$page ]] || fail 'The update renderer is incomplete.'
done
if [[ -n $expected_version ]]; then
    version_file=$programs/release-version
    [[ -f $version_file && -s $version_file && $(stat -c '%s' -- "$version_file") -le 130 ]] ||
        fail 'The update bundle is missing its release version.'
    bundle_version=$(<"$version_file")
    if [[ $bundle_version == *[[:space:][:cntrl:]]* ]] ||
        { ! cmp -s -- "$version_file" <(printf '%s\n' "$bundle_version") &&
          ! cmp -s -- "$version_file" <(printf '%s' "$bundle_version"); }; then
        fail 'The update bundle must declare exactly one release version.'
    fi
    [[ ${bundle_version#v} == "$expected_version" ]] ||
        fail 'The update bundle version does not match the verified release.'
fi

"$installer" --bundle "$bundle"

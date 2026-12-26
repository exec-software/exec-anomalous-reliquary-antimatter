#!/usr/bin/env python3
"""Qualify verified ELF archive updates in a disposable per-user install."""

from argparse import ArgumentParser
import gzip
from hashlib import file_digest, sha256
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env, request


TOP = "antimatter-next"


def checksum(path):
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest()


def entry(name, kind=tarfile.REGTYPE, content=b"fixture", linkname="", mode=None):
    item = tarfile.TarInfo(name)
    item.type = kind
    item.mode = mode if mode is not None else 0o755 if kind == tarfile.DIRTYPE else 0o644
    item.size = len(content) if kind == tarfile.REGTYPE else 0
    item.linkname = linkname
    return item, io.BytesIO(content) if item.size else None


def archive_entries(path, members, *, append=False):
    # Separate gzip members exercise the listing's treatment of zero blocks.
    with gzip.open(path, "ab" if append else "wb") as output, tarfile.open(fileobj=output, mode="w|") as archive:
        for item, data in members:
            archive.addfile(item, data)
    path.chmod(0o600)
    return path


def verify(bundle, room):
    environment = private_env(room / "profile") | {"XDG_BIN_HOME": str(room / "programs")}
    state = Path(environment["XDG_DATA_HOME"]) / "antimatter-next-install"
    current = state / "current"
    profile = Path(environment["XDG_DATA_HOME"]) / "antimatter-next"
    profile.mkdir(0o700)
    marker = profile / "existing"
    marker.write_text("Disposable user state.")
    archive_dir = room / "archive staging"
    archive_dir.mkdir(0o700)

    subprocess.run([bundle / "install"], env=environment, cwd=room, capture_output=True, check=True, timeout=30)
    initial = current.resolve(strict=True)
    worker = initial / "bin/antimatter-apply-update"
    saved = initial / "share/antimatter/renderer/index.html"
    original_bytes = saved.read_bytes()
    wrapper = Path(environment["XDG_BIN_HOME"]) / "antimatter-next"
    wrapper_before = wrapper.stat().st_ino

    def update(archive, *, expected=0, digest=None, size=None, extra_env=None):
        result = subprocess.run([
            worker, archive, digest or checksum(archive), str(archive.stat().st_size if size is None else size),
        ], env=environment | (extra_env or {}), cwd=room, capture_output=True, text=True, timeout=40)
        assert result.returncode == expected, (archive, result.stdout, result.stderr)
        assert not list(Path(environment["TMPDIR"]).glob("antimatter-update.*")), "Worker left temporary artifacts."
        return result

    def unchanged(active, count):
        assert current.resolve(strict=True) == active
        assert len(list((state / "releases").iterdir())) == count
        assert marker.read_text() == "Disposable user state."
        assert saved.read_bytes() == original_bytes and wrapper.stat().st_ino == wrapper_before

    cases = {
        "outside-root": [entry("other/data")],
        "absolute": [entry("/antimatter-next/absolute")],
        "traversal": [entry(f"{TOP}/../outside")],
        "dot-segment": [entry(f"{TOP}/./outside")],
        "empty-segment": [entry(f"{TOP}//outside")],
        "escaped-name": [entry(f"{TOP}/escaped\nname")],
        "whitespace": [entry(f"{TOP}/two words")],
        "duplicate": [entry(f"{TOP}/same"), entry(f"{TOP}/same")],
        "file-parent": [entry(f"{TOP}/child/deeper"), entry(f"{TOP}/child")],
        "symlink": [entry(f"{TOP}/linked", tarfile.SYMTYPE, linkname="../outside")],
        "hardlink": [entry(f"{TOP}/data"), entry(f"{TOP}/linked", tarfile.LNKTYPE, linkname=f"{TOP}/data")],
        "fifo": [entry(f"{TOP}/pipe", tarfile.FIFOTYPE)],
        "device": [entry(f"{TOP}/device", tarfile.CHRTYPE)],
        "setuid": [entry(f"{TOP}/marked", mode=0o4755)],
    }
    root_entry = entry(TOP, tarfile.DIRTYPE)
    for label, members in cases.items():
        rejected = archive_entries(archive_dir / f"{label}.tar.gz", [root_entry, *members])
        assert "invalid, duplicate, or unsupported member" in update(rejected, expected=1).stderr
        unchanged(initial, 1)
    for kind, label in [(b"D", "directory"), (b"S", "file")]:
        rejected = archive_entries(archive_dir / f"legacy-{label}.tar.gz",
                                   [root_entry, entry(f"{TOP}/legacy", kind, mode=0o755)])
        assert f"unsupported {label} member" in update(rejected, expected=1).stderr
        unchanged(initial, 1)

    too_many = archive_entries(archive_dir / "entry-limit.tar.gz",
                               (entry(TOP, tarfile.DIRTYPE) if idx == 0 else entry(f"{TOP}/f-{idx}", content=b"")
                                for idx in range(16385)))
    assert "invalid, duplicate, or unsupported member" in update(too_many, expected=1).stderr
    repeated = archive_entries(archive_dir / "concatenated.tar.gz", [root_entry, entry(f"{TOP}/same")])
    archive_entries(repeated, [entry(f"{TOP}/same")], append=True)
    assert "invalid, duplicate, or unsupported member" in update(repeated, expected=1).stderr
    sparse_tree = room / "sparse-fixture" / TOP
    sparse_tree.mkdir(parents=True)
    with sparse_tree.joinpath("over-limit").open("wb") as stream:
        stream.truncate(1073741825)
    sparse = archive_dir / "expanded-limit.tar.gz"
    sparse.touch(mode=0o600)
    subprocess.run(["tar", "--format=pax", "--sparse", "-czf", sparse, "-C", sparse_tree.parent, TOP],
                   check=True, env=environment, timeout=12)
    assert sparse.stat().st_size < 16384
    assert "invalid, duplicate, or unsupported member" in update(sparse, expected=1).stderr
    unchanged(initial, 1)

    incomplete = archive_entries(archive_dir / "incomplete.tar.gz", [root_entry])
    assert "bundle is incomplete" in update(incomplete, expected=1).stderr
    corrupted = archive_dir / "invalid-gzip.tar.gz"
    corrupted.write_bytes(b"Plain bytes are not gzip.")
    corrupted.chmod(0o600)
    assert "not valid gzip" in update(corrupted, expected=1).stderr
    assert "checksum did not match" in update(incomplete, expected=1, digest=sha256(b"different").hexdigest()).stderr
    assert "match the verified size" in update(incomplete, expected=1, size=incomplete.stat().st_size + 1).stderr
    assert "invalid path, checksum, or size" in update(incomplete, expected=1, size=268435457).stderr
    incomplete.chmod(0o644)
    assert "must be private" in update(incomplete, expected=1).stderr
    incomplete.chmod(0o600)
    link = archive_dir / "link.tar.gz"
    link.symlink_to(incomplete)
    assert "not an owned regular file" in update(link, expected=1).stderr
    public = room / "public"
    public.mkdir()
    public.chmod(0o777)
    assert "private or sticky" in update(incomplete, expected=1, extra_env={"TMPDIR": str(public)}).stderr
    assert not list(public.iterdir())
    unchanged(initial, 1)

    upgrade = room / "payload" / TOP
    upgrade.parent.mkdir(mode=0o700)
    shutil.copytree(bundle, upgrade)
    text = upgrade / "licenses/verified-update.txt"
    text.write_text("Updated from a checked archive.")
    marker_bytes = b"<!-- verified update fixture -->"
    with upgrade.joinpath("share/antimatter/renderer/index.html").open("ab") as index:
        index.write(marker_bytes)
    # A normal update carries its own installer, but the worker must execute
    # the currently installed trusted installer, even when these bytes differ.
    (upgrade / "install").write_text("#!/bin/sh\nexit 86\n")
    (upgrade / "licenses" / ("long-" + "x" * 122 + ".txt")).write_text("GNU long-name fixture.")
    archive = archive_dir / "Verified Linux Update.tar.gz"
    archive.touch(mode=0o600)
    subprocess.run(["tar", "--sort=name", "--numeric-owner", "--owner=0", "--group=0", "-czf", archive,
                    "-C", upgrade.parent, TOP], check=True, env=environment, timeout=30)
    archive.chmod(0o400)
    original_checksum = checksum(archive)
    assert "Installed Antimatter Next" in update(archive, extra_env={"TAR_OPTIONS": "--exclude=antimatter-next/bin/*"}).stdout
    next_release = current.resolve(strict=True)
    assert next_release != initial and initial.is_dir()
    assert checksum(archive) == original_checksum
    assert next_release.joinpath("licenses/verified-update.txt").read_text() == text.read_text()
    assert next_release.joinpath("install").read_text() == "#!/bin/sh\nexit 86\n"
    assert next_release.joinpath("bin/nilinterpreter").stat().st_mode & 0o777 == 0o700
    subprocess.run([wrapper, "--help"], cwd=room, env=environment, capture_output=True, check=True, timeout=8)
    with packaged_server(current, room, environment) as port:
        status, html = request(port, "GET", "/")
        assert status == 200 and marker_bytes in html
    unchanged(next_release, 2)
    update(archive)
    unchanged(next_release, 2)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-update-worker-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("The ELF update worker rejected unsafe archives without changing current and installed a verified release in private XDG state.")

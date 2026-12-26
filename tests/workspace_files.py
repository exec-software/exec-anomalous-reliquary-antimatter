"""Verify Matrix workspace file DTOs and root/revision guards on Linux."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def tool(name, override):
    if os.environ.get(override):
        return Path(os.environ[override])
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    return sdk / "bin" / name if (sdk / "bin").is_dir() else sdk / name


def main():
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    with tempfile.TemporaryDirectory(prefix="antimatter-workspace-direct-") as folder:
        base = Path(folder)
        program = base / "workspace-files.nil"
        subprocess.run([
            tool("nilcompiler", "NIL_COMPILER"), "--quiet", "--no-bundle",
            "-I", std, "-I", ROOT / "backend", "-o", program, ROOT / "tests/workspace_files.matrix",
        ], check=True, timeout=30)
        verify(base, tool("nilinterpreter", "NIL_INTERPRETER"), program)
    print("Matrix workspace file snapshots, guarded replacements, and file tree changes passed.")


def verify(base, interpreter, program):
    profile = base / 'profile'
    profile.mkdir(mode=0o700)
    project = base / 'project'
    project.mkdir()
    (project / 'folder2').mkdir()
    (project / 'folder10').mkdir()
    (project / '.secret-directory').mkdir()
    (project / 'x.txt').write_text('alpha ☀\r\n')
    (project / 'file10.txt').write_text('')
    (project / 'file2.txt').write_text('')
    (project / '.gitignore').write_text('')
    (project / 'bad-utf8.bin').write_bytes(b'hello\xff')
    (project / 'nul.bin').write_bytes(b'hello\x00world')
    (project / 'build.nil').write_text('NIL preview')
    (project / 'folder2' / 'child').write_text('nested')
    outside = base / 'outside'
    outside.mkdir()
    (outside / 'secret').write_text('outside')
    (project / 'linked-file').symlink_to(outside / 'secret')
    (project / 'linked-directory').symlink_to(outside, target_is_directory=True)
    os.link(outside / 'secret', project / 'hard-linked-file')
    project_alias = base / 'alias'
    project_alias.symlink_to(project, target_is_directory=True)
    os.mkfifo(project / 'pipe')

    def call(action, path='', *args, root=project, outcome=0, raw=False):
        completed = subprocess.run(
            [interpreter, "--no-ai", program, "--", profile, action, root, path, *map(str, args)],
            capture_output=True, check=False, timeout=20,
        )
        assert completed.returncode == outcome, (action, path, completed.returncode, completed.stdout[:200], completed.stderr)
        text = completed.stdout.decode().strip()
        if outcome != 0 or raw:
            return text
        return json.loads(text)

    call('open', outcome=1)
    call('create', 'unconfirmed.txt', 'file', outcome=1)
    assert not (project / 'unconfirmed.txt').exists()
    call('admit', root=project_alias, outcome=1)
    assert call('admit', raw=True) == str(project)
    assert stat.S_IMODE((profile / 'workspaces.json').stat().st_mode) == 0o600
    assert call('status')['available']
    unconfirmed = call('unconfirmed')
    assert unconfirmed['path'] == str(project) and not unconfirmed['available'] and not unconfirmed['confirmed']
    entries = call('open')['entries']
    assert [item['name'] for item in entries[:3]] == ['folder2', 'folder10', '.secret-directory'], entries
    names = [item['name'] for item in entries]
    assert names.index('file2.txt') < names.index('file10.txt')
    assert names[-1] == '.gitignore'
    assert 'linked-file' not in names and 'linked-directory' not in names and 'pipe' not in names
    assert call('list', str(project / 'folder2'))[0]['path'] == 'folder2/child'
    for forbidden in (
        "../outside/secret", "folder2/../x.txt", "folder2//child", str(outside / "secret"),
        "linked-file", "linked-directory/secret",
    ):
        call("read", forbidden, outcome=1)
    for item in ("bad-utf8.bin", "nul.bin", "build.nil"):
        observed = call('read', item)
        assert observed['binary'] is True and observed['text'] == '', observed
    current = call('read', str(project / 'x.txt'))
    assert current['path'] == 'x.txt' and current['text'] == 'alpha ☀\r\n'
    assert current['revision'] == sha256((project / 'x.txt').read_bytes()).hexdigest()
    assert call('unchanged', 'x.txt', current['modified']) is True
    replacement = base / 'replacement'
    replacement.write_text('updated 💡\n')

    def expect(dto):
        return json.dumps({"root": str(project), "revision": dto["revision"]})
    call("write", "x.txt", replacement, "null", outcome=1)
    wrong_root = json.dumps({"root": str(outside), "revision": current["revision"]})
    call("write", "x.txt", replacement, wrong_root, outcome=1)
    (project / "x.txt").chmod(0o751)
    written = call("write", "x.txt", replacement, expect(current))
    assert written['text'] == 'updated 💡\n'
    assert written['revision'] == sha256(replacement.read_bytes()).hexdigest()
    assert stat.S_IMODE((project / 'x.txt').stat().st_mode) == 0o751
    # Same timestamps cannot hide a content edit from the replacement guard.
    timestamps = (project / 'x.txt').stat()
    (project / 'x.txt').write_text('external unchanged timestamp')
    os.utime(project / 'x.txt', ns=(timestamps.st_atime_ns, timestamps.st_mtime_ns))
    assert call('unchanged', 'x.txt', written['modified']) is True
    assert 'changed on disk' in call('write', 'x.txt', replacement, expect(written), outcome=1)
    assert (project / 'x.txt').read_text() == 'external unchanged timestamp'
    call("read", "hard-linked-file", outcome=1)
    hard_link_revision = sha256((outside / "secret").read_bytes()).hexdigest()
    call("write", "hard-linked-file", replacement, expect({"revision": hard_link_revision}), outcome=1)
    assert (outside / "secret").read_text() == "outside"

    directory = call('create', 'tree/deep', 'directory')
    assert directory == call('list', 'tree')[0]
    assert directory['kind'] == 'directory' and directory['path'] == 'tree/deep'
    new_file = call('create', str(project / 'tree' / 'deep' / 'empty.txt'), 'file')
    assert new_file == call('list', 'tree/deep')[0]
    assert new_file['kind'] == 'file' and new_file['size'] == 0
    (project / 'tree' / 'deep' / 'empty.txt').write_text('preserve me')
    call('create', 'tree/deep/empty.txt', 'file', outcome=1)
    call('create', 'tree/deep', 'directory', outcome=1)
    call('create', 'bogus', 'unknown', outcome=1)
    call('rename', 'tree/deep/empty.txt', 'tree/deep/empty.txt', outcome=1)
    call('rename', 'tree/deep/empty.txt', 'x.txt', outcome=1)
    assert (project / 'x.txt').read_text() == 'external unchanged timestamp'
    renamed = call('rename', 'tree/deep/empty.txt', 'tree/new/location/renamed.txt')
    assert renamed == call('list', 'tree/new/location')[0]
    assert renamed['name'] == 'renamed.txt' and renamed['kind'] == 'file'
    assert (project / renamed['path']).read_text() == 'preserve me'
    assert not (project / 'tree' / 'deep' / 'empty.txt').exists()
    moved = call('rename', 'tree/new', str(project / 'tree' / 'moved'))
    assert moved['path'] == 'tree/moved' and moved['kind'] == 'directory'
    assert (project / 'tree' / 'moved' / 'location' / 'renamed.txt').is_file()

    for forbidden in ('', str(project), '../outside/secret', 'tree/./moved', 'tree//moved',
                      str(outside / 'secret'), 'linked-file', 'linked-directory/secret'):
        call('create', forbidden, 'file', outcome=1)
        call('rename', forbidden, 'tree/invalid-move', outcome=1)
        call('rename', 'tree/moved', forbidden, outcome=1)
        call('remove', forbidden, outcome=1)
    assert not (project / 'tree' / 'invalid-move').exists()
    (project / 'tree' / 'moved' / 'linked-directory').symlink_to(outside, target_is_directory=True)
    assert call('remove', str(project / 'tree')) is None
    assert not (project / 'tree').exists()
    assert call('remove', 'tree') is None
    assert call('remove', 'tree/missing/leaf') is None
    assert (outside / 'secret').read_text() == 'outside'
    assert (project / 'linked-directory').is_symlink() and (project / 'linked-file').is_symlink()

    input_text = 'a' * 65535 + '🌟' + '\x01' + 'b' * (4 * 1024 * 1024 - 65540)
    (project / 'large.txt').write_text(input_text)
    assert (project / 'large.txt').stat().st_size == 4 * 1024 * 1024
    big = call('read', 'large.txt')
    assert big['binary'] is False and big['text'] == input_text
    replacement.write_bytes(b"x" * (4 * 1024 * 1024))
    updated = call("write", "large.txt", replacement, expect(big))
    assert updated["size"] == 4 * 1024 * 1024
    assert updated["revision"] == sha256(replacement.read_bytes()).hexdigest()
    (project / "overflow.txt").write_bytes(b"a" * (4 * 1024 * 1024 + 1))
    call('read', 'overflow.txt', outcome=1)
    project.rename(base / 'old-project')
    project.symlink_to(outside, target_is_directory=True)
    assert call('status')['available'] is False
    call('read', 'secret', outcome=1)
    project.unlink()
    project.mkdir()
    (project / 'x.txt').write_text('new inode')
    assert call('status')['available'] is False
    call('read', 'x.txt', outcome=1)
    call('create', 'stale.txt', 'file', outcome=1)
    call('rename', 'x.txt', 'stale.txt', outcome=1)
    call('remove', 'x.txt', outcome=1)
    assert (project / 'x.txt').read_text() == 'new inode' and not (project / 'stale.txt').exists()
    assert call('admit', raw=True) == str(project)
    assert call('read', 'x.txt')['text'] == 'new inode'


if __name__ == '__main__':
    main()

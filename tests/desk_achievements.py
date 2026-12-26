#!/usr/bin/env python3
"""Check v65 Desk Achievements in a packaged ELF server and disposable renderer."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import HOST, bridge
from model_workloads import add_model, source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium, wait_for
from workspace_bridge import create_threads

VIEW = 'achievements:view'
RECORD = 'achievements:record'
SERIES = ['groundwork'] * 4 + ['craft'] * 4 + ['persistence', 'curiosity']
LOCKED = [{'state': 'locked', 'slot': slot, 'series': series} for slot, series in enumerate(SERIES)]


def redacted(view, earned):
    assert set(view) == {'version', 'tiles', 'unlocked', 'total', 'rewards'}
    assert view['version'] == 1 and view['total'] == 10 and view['unlocked'] == len(earned)
    assert [tile['id'] for tile in view['tiles'] if tile['state'] == 'unlocked'] == earned
    assert view['rewards'] == [tile['reward'] for tile in view['tiles'] if tile['state'] == 'unlocked']
    assert len(view['tiles']) == len(LOCKED)
    for tile, locked in zip(view['tiles'], LOCKED):
        if tile['state'] == 'locked':
            assert tile == locked
        else:
            assert set(tile) == set(locked) | {'id', 'name', 'description', 'icon', 'reward', 'at'}
            assert tile['slot'] == locked['slot'] and tile['series'] == locked['series']
            assert tile['reward']['kind'] in ('badge', 'theme', 'avatarSkin')
            assert datetime.fromisoformat(tile['at']).utcoffset().total_seconds() == 0


def verify_store(package, room):
    profile = private_dir(room / 'store-profile')
    path = profile / 'achievements.json'
    with application(package, room / 'store-first', profile) as (port, _):
        initial = bridge(port, VIEW)
        redacted(initial, [])
        assert not path.exists() and 'First Light' not in json.dumps(initial)
        for counter, amount in [(None, 1), ('not-an-event', 1), ('messages.sent', 0), ('messages.sent', -1)]:
            assert bridge(port, RECORD, counter, amount) == {'view': initial, 'unlocked': []}
        assert not path.exists()
        bridge(port, RECORD, status=400)
        bridge(port, VIEW, 'unexpected', status=400)
        first = bridge(port, RECORD, 'messages.sent')
        redacted(first['view'], ['first-light'])
        assert first['unlocked'] == [first['view']['tiles'][0]]
        timestamp = first['unlocked'][0]['at']
        assert path.stat().st_mode & 0o777 == 0o600
        assert json.loads(path.read_bytes()) == {
            'version': 1, 'counters': {'messages.sent': 1}, 'unlocked': {'first-light': timestamp},
        }
        previous = bridge(port, RECORD, 'messages.sent', 998.75)
        assert previous['unlocked'] == [] and previous['view'] == first['view']
        assert json.loads(path.read_bytes())['counters']['messages.sent'] == 999

    with application(package, room / 'store-restart', profile) as (port, _):
        assert bridge(port, VIEW) == first['view']
        with ThreadPoolExecutor(max_workers=4) as concurrent:
            results = list(concurrent.map(lambda _: bridge(port, RECORD, 'messages.sent'), range(4)))
        found = [tile for result in results for tile in result['unlocked']]
        assert len(found) == 1 and found[0]['id'] == 'thousand-exchanges'
        assert found[0]['reward'] == {'kind': 'avatarSkin', 'id': 'atoma', 'name': 'Atoma'}
        assert json.loads(path.read_bytes())['counters']['messages.sent'] == 1003
        redacted(bridge(port, VIEW), ['first-light', 'thousand-exchanges'])
        assert bridge(port, VIEW)['tiles'][0]['at'] == timestamp
        for event in ('builds.run', 'tools.approved', 'conflicts.resolved'):
            reply = bridge(port, RECORD, event)
            assert len(reply['unlocked']) == 1
        earned = bridge(port, VIEW)
        redacted(earned, ['first-light', 'green-build', 'trusted-hand', 'untangled', 'thousand-exchanges'])
        assert earned['tiles'][4]['reward'] == {'kind': 'theme', 'id': 'reactor', 'name': 'Reactor'}

    # Existing v1 stores keep trophies even when progress was lower or removed.
    compatibility = {'version': 1, 'counters': {'messages.sent': 0, 'extra': 500, 'projects.opened': 8.75},
                     'unlocked': {'first-light': timestamp, 'removed-trophy': timestamp}}
    put_private(path, json.dumps(compatibility).encode())
    with application(package, room / 'store-legacy', profile) as (port, _):
        assert bridge(port, VIEW) == first['view']
        assert bridge(port, RECORD, 'projects.opened')['unlocked'] == []
        result = bridge(port, RECORD, 'projects.opened')
        redacted(result['view'], ['first-light', 'many-rooms'])
        assert result['unlocked'] == [result['view']['tiles'][7]]
        assert json.loads(path.read_bytes())['counters'] == {'projects.opened': 10}
        put_private(path, b'{broken legacy record')
        redacted(bridge(port, VIEW), [])
        assert bridge(port, RECORD, 'library.opened')['unlocked'][0]['id'] == 'library-card'
        outside = room / 'outside'
        put_private(outside, b'do not follow')
        path.unlink()
        path.symlink_to(outside)
        bridge(port, VIEW, status=422)
        bridge(port, RECORD, 'messages.sent', status=422)
        assert outside.read_bytes() == b'do not follow' and path.is_symlink()


def verify_renderer(package, room, browser):
    scripts = list((package / 'share/antimatter/renderer/assets').glob('*.js'))
    assert scripts
    for script in scripts:
        data = script.read_bytes()
        assert b'A Thousand Exchanges' not in data and b'Opened a conversation and said something to it.' not in data
    profile = private_dir(room / 'renderer-profile')
    project = private_dir(room / 'Fixture project')
    path = profile / 'achievements.json'
    put_private(path, b'{"version":1,"counters":{"projects.opened":9},"unlocked":{}}')
    run = room / 'renderer-run'
    with source(stream=True) as (endpoint, requests), application(package, run, profile) as (port, _):
        create_threads(port, 'achievement-chat')
        bridge(port, 'setup:complete')
        bridge(port, 'whiteboard:set-enabled', True)
        add_model(port, endpoint, 'desk-fixture', 'openai-compatible')
        with chromium(room, browser) as debug:
            with subprocess.Popen(['node', Path(__file__).with_suffix('.mjs'), debug, f'http://{HOST}:{port}/',
                                   OWNER]) as renderer:
                try:
                    exchange = run / 'exchange'
                    picker = exchange / 'folder-request'

                    def requested_folder():
                        assert renderer.poll() is None, 'Renderer exited before requesting a workspace'
                        return picker.is_file()

                    wait_for(requested_folder, 'the native workspace folder request', timeout=35)
                    receipt = json.loads(picker.read_bytes())['id']
                    reply = exchange / 'fixture-folder-reply'
                    put_private(reply, json.dumps({'id': receipt, 'path': str(project), 'error': ''}).encode())
                    reply.replace(exchange / 'folder-reply')
                    assert renderer.wait(timeout=40) == 0
                finally:
                    if renderer.poll() is None:
                        renderer.kill()
        assert len(requests) == 1 and requests[0]['messages'][-1]['content'] == 'Synthetic achievement prompt'
        expected = ['first-light', 'library-card', 'on-the-board', 'house-style', 'many-rooms', 'spin-cycle']
        earned = bridge(port, VIEW)
        redacted(earned, expected)
        counts = json.loads(path.read_bytes())['counters']
        assert counts == {'messages.sent': 1, 'projects.opened': 10, 'whiteboard.opened': 1,
                          'library.opened': 2, 'themes.applied': 1, 'dial.spun': 24}
    with application(package, room / 'renderer-restart', profile) as (port, _):
        assert bridge(port, VIEW) == earned
        assert bridge(port, RECORD, 'dial.spun', 8)['unlocked'] == []


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--package', required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument('--browser', type=shutil.which, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix='am-desk-achievements-') as temporary:
        room = Path(temporary)
        verify_store(args.package, room)
        verify_renderer(args.package, room, args.browser)
    print('Verified locked tiles, private durable cosmetic unlocks, and six live Desk counters.')

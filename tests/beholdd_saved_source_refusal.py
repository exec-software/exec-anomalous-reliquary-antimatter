#!/usr/bin/env python3
"""Qualify the v65 generic-source schema retry over private HTTPS."""

from argparse import ArgumentParser
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from beholdd_core_tool_catalogue import VALID, OMITTED, seed_tool_catalogue
from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from image_preview import choose
from local_chat import MODEL, wait_for_update
from mcp_stdio import SERVER, wait_row
from memory_tools import call
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads

SOURCE = 'saved-compatible-fixture'
UNLEARNED = 'other-compatible-fixture'
REMOVED = 'removed-compatible-fixture'
PAGE = 'saved-beholdd-refusal'
KEY = 'private-fixture-beholdd-original'
ROTATED = 'private-fixture-beholdd-rotated'
ERROR = {'param': 'tools', 'type': 'invalid_request_error', 'code': 'invalid_request',
         'message': 'parameters.properties.subject: unsupported JSON Schema keyword "maxLength"'}


@dataclass(frozen=True)
class Reply:
    code: int
    body: bytes
    kind: str = 'application/json'
    framing: str = 'fixed'


def document(payload, code=200, framing='fixed'):
    return Reply(code, json.dumps(payload).encode(), framing=framing)


def refusal(status=400, framing='fixed', **fields):
    return document({'error': ERROR | fields}, status, framing)


def verify(package, root):
    profile = private_dir(root / 'profile')
    exchange = private_dir(root / 'exchange')
    workspace = private_dir(root / 'confirmed workspace')
    put_private(exchange / 'window-authority', OWNER.encode())
    env = private_env(root / 'runtime') | {
        'ANTIMATTER_STATE_DIR': str(profile), 'ANTIMATTER_FOLDER_EXCHANGE': str(exchange),
        'ANTIMATTER_CA_FILE': str(root / 'root.pem'),
    }
    fixture = seed_tool_catalogue(root, Path(env['HOME']), profile)
    calls = [call('permitted', VALID, subject='safe fixture'), call('withheld', OMITTED, subject='must not execute')]
    allowed = document({'choices': [{'message': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}]})
    end = document({'choices': [{'message': {'content': 'Fixture finished.'}, 'finish_reason': 'stop'}]})
    accepted = ('data: {"choices":[{"delta":{"content":"Visible inference"}}]}\n\n'
                'data: ' + json.dumps({'error': ERROR}) + '\n\n').encode()
    plans = {
        'Projected retry': [refusal(framing='chunked'), allowed, end],
        'Remembered projection': [end],
        'Clean generic': [end],
        'Known source rotated': [end],
        'Repeat refusal': [refusal(), refusal()],
        'Unrelated status': [refusal(status=422)],
        'Wrong parameter': [refusal(param='messages')],
        'Wrong type': [refusal(type='tool_error')],
        'Wrong code': [refusal(code='unsupported_value')],
        'Wrong message': [refusal(message=ERROR['message'] + ' after inference')],
        'Unadmitted tools': [refusal()],
        'Oversized length': [Reply(400, refusal().body + b' ' * 65536)],
        'Oversized chunk': [Reply(400, refusal().body + b' ' * 65536, framing='chunked')],
        'Unfinished refusal': [refusal(framing='unfinished')],
        'Accepted completion': [Reply(200, accepted, 'text/event-stream')],
        'Rotated credential': [refusal(framing='gated')],
        'Removed source': [refusal(framing='gated')],
    }
    captured = {name: [] for name in plans}
    gated = Event()
    release = Event()
    release_unfinished = Event()

    class Source(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_args):
            pass

        def do_GET(self):
            assert self.path == '/v1/models'
            self.send(document({'data': [{'id': MODEL, 'name': 'Synthetic TLS model'}]}))

        def send(self, reply):
            self.send_response(reply.code)
            self.send_header('Content-Type', reply.kind)
            if reply.framing == 'chunked':
                self.send_header('Transfer-Encoding', 'chunked')
            else:
                self.send_header('Content-Length', str(len(reply.body) + (reply.framing == 'unfinished')))
            self.end_headers()
            with suppress(ConnectionError):
                if reply.framing == 'chunked':
                    for body in (reply.body[:8], reply.body[8:]):
                        self.wfile.write(f'{len(body):x}\r\n'.encode() + body + b'\r\n')
                    self.wfile.write(b'0\r\n\r\n')
                elif reply.framing == 'gated':
                    self.wfile.write(reply.body[:8])
                    self.wfile.flush()
                    gated.set()
                    assert release.wait(5)
                    self.wfile.write(reply.body[8:])
                else:
                    self.wfile.write(reply.body)
                    if reply.framing == 'unfinished':
                        self.wfile.flush()
                        release_unfinished.wait(5)

        def do_POST(self):
            assert self.path == '/v1/chat/completions'
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            name = next(row['content'] for row in reversed(body['messages']) if row['role'] == 'user')
            rows = captured[name]
            rows.append((self.headers.get('Authorization'), self.path, body))
            self.send(plans[name][len(rows) - 1])

    with tls_server(root, Source) as (endpoint, _), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        sources = {identifier: bridge(port, 'providers:add', {
            'id': identifier, 'name': identifier, 'kind': 'openai-compatible',
            'baseUrl': f'https://localhost:{endpoint}/v1', 'protocol': 'openai-chat', 'apiKey': KEY,
            'models': [{'id': MODEL, 'name': 'Synthetic TLS model'}],
        }) for identifier in (SOURCE, UNLEARNED, REMOVED)}
        create_threads(port, 'project')
        choose(port, exchange, 'project', workspace)
        bridge(port, 'mcp:connect', SERVER, OWNER)
        wait_row(port, lambda row: row['connected'], 'synthetic workspace MCP catalogue')
        assert bridge(port, 'chat:renderer-ready', OWNER, PAGE)

        def open_turn(name, identifier=UNLEARNED, *, use_tools=True):
            request = prepare(port, sources[identifier], name, name.lower().replace(' ', '-'), 'project')
            request.update(accessMode='full', useTools=use_tools)
            saved = bridge(port, 'conversations:load')
            saved['threads'][0]['accessMode'] = 'full'
            bridge(port, 'conversations:save', saved)
            return bridge(port, 'chat:stream', request, OWNER, PAGE)

        def settle(token):
            return wait_for_update(port, token, 0, lambda state: state['phase'] in ('complete', 'failed'))

        def catalogue(request):
            return {item['function']['name']: item['function']['parameters'] for item in request['tools']}

        token = open_turn('Projected retry', SOURCE)
        result = settle(token)
        assert result['phase'] == 'complete', result
        assert any(event['kind'] == 'content' and event['content'] == 'Fixture finished.' for event in result['events'])
        attempts = captured['Projected retry']
        assert len(attempts) == 3 and all(row[:2] == (f'Bearer {KEY}', '/v1/chat/completions') for row in attempts)
        first, retry, continued = (row[2] for row in attempts)
        assert {key: value for key, value in first.items() if key != 'tools'} == {key: value for key, value in retry.items() if key != 'tools'}
        assert OMITTED in catalogue(first) and OMITTED not in catalogue(retry) and catalogue(retry) == catalogue(continued)
        assert catalogue(first)[VALID]['properties']['subject']['maxLength'] == 24
        assert catalogue(retry)[VALID]['properties'] == {'subject': {'type': 'string'},
            'tags': {'type': 'array', 'items': {'type': 'string', 'enum': ['lookup', 'metadata']}}}
        assert 'withheld' not in json.dumps(continued['messages'])
        assert [row['params']['name'] for row in fixture.messages if row['method'] == 'tools/call'] == ['read_fixture']

        assert settle(open_turn('Remembered projection', SOURCE))['phase'] == 'complete'
        assert len(captured['Remembered projection']) == 1 and OMITTED not in catalogue(captured['Remembered projection'][0][2])
        assert settle(open_turn('Clean generic'))['phase'] == 'complete'
        assert OMITTED in catalogue(captured['Clean generic'][0][2])
        bridge(port, 'providers:credential-replace', {'id': SOURCE, 'apiKey': ROTATED})
        assert settle(open_turn('Known source rotated', SOURCE))['phase'] == 'complete'
        assert captured['Known source rotated'][0][0] == f'Bearer {ROTATED}'
        assert OMITTED in catalogue(captured['Known source rotated'][0][2])
        for name in ('Unrelated status', 'Wrong parameter', 'Wrong type', 'Wrong code', 'Wrong message',
                     'Unadmitted tools', 'Oversized length', 'Oversized chunk', 'Accepted completion'):
            state = settle(open_turn(name, use_tools=name != 'Unadmitted tools'))
            if name == 'Accepted completion':
                assert any(event['kind'] == 'content' and event['content'] == 'Visible inference' for event in state['events']), state
            else:
                assert state['phase'] == 'failed', (name, state)
                if not name.startswith('Oversized'):
                    status = 422 if name == 'Unrelated status' else 400
                    assert state['error'] == f'Model server returned HTTP {status}.', (name, state)
            assert len(captured[name]) == 1, (name, captured[name])
        assert 'tools' not in captured['Unadmitted tools'][0][2]

        start = monotonic()
        try:
            unfinished = settle(open_turn('Unfinished refusal'))
        finally:
            release_unfinished.set()
        assert unfinished['phase'] == 'failed' and 1.5 < monotonic() - start < 4, unfinished
        assert unfinished['error'] == 'Model server returned HTTP 400.', unfinished
        assert len(captured['Unfinished refusal']) == 1

        token = open_turn('Rotated credential')
        try:
            assert gated.wait(2), 'The source has not received the frozen credential'
            bridge(port, 'providers:credential-replace', {'id': UNLEARNED, 'apiKey': ROTATED})
        finally:
            release.set()
        rotated = settle(token)
        assert rotated['phase'] == 'failed' and 'credentials changed' in rotated['error'], rotated
        assert len(captured['Rotated credential']) == 1 and captured['Rotated credential'][0][0] == f'Bearer {KEY}'

        gated.clear()
        release.clear()
        token = open_turn('Removed source', REMOVED)
        try:
            assert gated.wait(2), 'The source has not received the frozen request'
            assert bridge(port, 'providers:delete', REMOVED)
        finally:
            release.set()
        removed = settle(token)
        assert removed['phase'] == 'failed' and 'source or its credentials changed' in removed['error'], removed
        assert len(captured['Removed source']) == 1

        repeated = settle(open_turn('Repeat refusal'))
        assert repeated['phase'] == 'failed' and repeated['error'] == 'Model server returned HTTP 400.', repeated
        assert len(captured['Repeat refusal']) == 2


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--package', required=True, type=Path)
    options = parser.parse_args()
    with TemporaryDirectory(prefix='am-beholdd-saved-source-') as folder:
        verify(options.package.resolve(strict=True), Path(folder))
    print('Verified the one-shot v65 schema retry, unchanged authority, and withheld tools over TLS.')

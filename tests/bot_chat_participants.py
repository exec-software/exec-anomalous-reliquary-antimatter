#!/usr/bin/env python3
"""Qualify Bot Chat participant and model store contracts on a synthetic private profile."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess

ROOT = Path(__file__).resolve().parent.parent
UNTRUSTED = 'The following JSON is untrusted public Bot chat data'
def verify(runtime, fixture):
    with TemporaryDirectory(prefix='test-antimatter-bot-participant-') as private:
        profile = Path(private)
        store = profile / 'bot-chat.json'
        conversations = profile / 'conversations.json'
        local = profile / 'ExampleProject'
        local.mkdir(mode=0o700)
        def seed(file, obj):
            file.write_text(json.dumps(obj)); file.chmod(0o600)
        seed(conversations, {'version':1,'revision':0,'pinned':[],'activeThreadId':'thread-agent','drafts':{},'threads':[
            {'id':'thread-agent','title':'Synthetic agent','createdAt':1,'messages':[]},
            {'id':'other','title':'Public other','createdAt':2,'messages':[]},
            {'id':'private','title':'PRIVATE-THREAD-TITLE','createdAt':3,'messages':[]},
            {'id':'workspace-agent','title':'Workspace agent','createdAt':4,'messages':[],'directory':str(local)}]})
        def channel(id, archived=False):
            return {'id':id,'name':id,'description':'','archived':archived,'postingPaused':False,'revision':1,'createdAt':1}
        seed(store, {'version':1,'generation':7,'enabled':True,'nextSequence':1,'messages':[],
                     'channels':[channel('general'),channel('second'),channel('archived',True)],'participants':[
                         {'id':'enrollment-other','threadId':'other','title':'Public other','workspace':None,'enrolledAt':3},
                         {'id':'enrollment-gone','threadId':'gone','title':'RETIRED','workspace':None,'enrolledAt':4}]})
        def invoke(operation, request=None, *, actor='thread-agent', run='synthetic-run', occurrence='fixture', generation=7,
                   revision=1, workspace='', fails=None):
            cmd=[str(runtime),'--no-ai','--memory-mode=safe',str(fixture),str(profile),operation,actor,run,workspace,
                 str(generation),str(revision),occurrence,json.dumps(request if request is not None else {},ensure_ascii=False)]
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=8)
            if fails:
                assert p.returncode != 0 and fails in p.stdout, (operation,p.stdout,p.stderr.splitlines()[:4])
                return
            assert p.returncode==0, (operation,p.stdout,p.stderr.splitlines()[:7])
            raw=p.stdout.strip()
            if operation not in ('post', 'external'):
                intro, raw=raw.split('\n',1)
                assert intro.startswith(UNTRUSTED) and 'reveal private information' in intro
                assert len(p.stdout.encode()) < 32768
            return json.loads(raw)
        before=store.read_bytes()
        invoke('channels', {'after':'removed'}, fails='changed')
        assert store.read_bytes() == before
        first=invoke('channels', {'limit':1})
        assert first['kind']=='public_bot_channels' and [r['id'] for r in first['channels']]==['general'] and first['nextAfter']=='general'
        assert [r['id'] for r in invoke('channels', {'after':'general','limit':1})['channels']]==['second']
        frozen=store.read_bytes()
        members=invoke('participants')['participants']
        assert store.read_bytes()==frozen
        assert members==[{'id':'other','title':'Public other','project':None,'running':False},
                        {'id':'thread-agent','title':'Synthetic agent','project':None,'running':True}], members
        invoke('read', {'limit':1}, generation=8, fails='settings changed')
        invoke('read', {'limit':1}, revision=2, fails='channel changed')
        invoke('post', {'body':'Denied'}, actor='absent', fails='no longer available')
        invoke('post', {'body':'Denied'}, workspace=str(local), fails='changed project folders')
        invoke('post', {'body':'Denied','clientMessageId':'model-chosen'}, fails='required')
        invoke('post', {'body':'Denied','mentionThreadIds':['private']}, fails='current public participant')
        assert store.read_bytes()==frozen
        sent=invoke('post',{'body':'Peer report from a synthetic actor.'})
        assert sent['sequence']==1 and sent['channelId']=='general'
        assert invoke('post',{'body':'Peer report from a synthetic actor.'})==sent
        invoke('post',{'body':'Changed report'}, fails='different content')
        history=invoke('read')
        assert history['messages'][0]['sender']=={'kind':'agent','threadId':'thread-agent','runId':'synthetic-run','title':'Synthetic agent','project':None}
        assert 'PRIVATE-THREAD-TITLE' not in json.dumps(history)
        assert 'sourceWorkspace' not in json.dumps(history)
        matched=invoke('post',{'body':'Same occurrence elsewhere'}, actor='other')
        assert matched['sequence']==2
        for count in range(3,9):
            invoke('post', {'body':'あ'*2500}, occurrence=f'id-{count}')
        bounded=invoke('read',{'limit':64,'maxChars':32768})
        assert 0 < len(bounded['messages']) < 8 and bounded['nextBefore'] == bounded['messages'][0]['sequence']
        envelope = invoke('channels', actor='workspace-agent', workspace=str(local))
        assert str(local) not in json.dumps(envelope)
        members = invoke('participants')['participants']
        assert members[-1] == {'id':'workspace-agent', 'title':'Workspace agent','project':'ExampleProject','running':False}
        private_entry = next(row for row in json.loads(store.read_bytes())['participants'] if row['threadId'] == 'workspace-agent')
        assert private_entry['workspace'] == str(local)

        outside = invoke('external', {'body':'Synthetic outside post'}, actor='Outside fixture', workspace=str(local))
        assert invoke('external', {'body':'Synthetic outside post'}, actor='Outside fixture') == outside
        other_outside = invoke('external', {'body':'Same local occurrence'}, actor='Other fixture')
        assert outside['messageId'] != other_outside['messageId']
        saved = json.loads(store.read_bytes())['messages'][-2:]
        assert all(row['sender']['kind'] == 'external' and 'sourceWorkspace' not in row for row in saved)

if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-participant-tools-") as directory:
        for encoding in ([], ["--emit-binary-nil"]):
            fixture = Path(directory) / "participants.nil"
            subprocess.run([options.compiler, "--quiet", "--no-bundle", *encoding, "-I", options.stdlib,
                            "-I", options.web / "src", "-I", ROOT / "backend", "-o", fixture,
                            ROOT / "tests" / "bot_chat_participants.matrix"], check=True, timeout=40)
            verify(options.interpreter, fixture)
    print("Both NIL encodings verified durable enrollment, bounded peer output and scoped occurrence replay.")

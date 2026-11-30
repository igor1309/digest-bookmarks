import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

script = Path(__file__).with_name('bookmarks.py')
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    state = root / 'state'
    def run(*args, ok=True, err=None):
        p = subprocess.run([sys.executable, str(script), '--state-dir', str(state), *args], capture_output=True, text=True)
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        assert 'Traceback' not in p.stderr, p.stderr
        out = json.loads(p.stdout)
        if err: assert err in out['error'], out
        return out
    def begin(run_id, *sources, chat='tg:900', digest='ai', ok=True, err=None):
        return run('begin', '--digest', digest, '--chat', chat, '--run-id', run_id,
                   '--bootstrap', '2026-10-20T00:00:00+03:00', *sources, ok=ok, err=err)
    def files(start):
        rd = Path(start['run_dir'])
        (rd/'report.md').write_text('A durable digest'); (rd/'archive.json').write_text('[]')
        return rd
    def stage(b, ok=True, err=None, digest='ai'):
        (root/'batch.json').write_text(json.dumps(b)); return run('stage', '--digest', digest, str(root/'batch.json'), ok=ok, err=err)
    def commit(run_id, report, chat='tg:900', ok=True, err=None):
        return run('commit', '--digest', 'ai', run_id, '--delivered-chat', chat, '--delivered-report', report,
                   '--delivery-evidence', 'test-only fixture', ok=ok, err=err)

    # nothing runs before the owner configures the digest
    begin('test1', 'tg:1', ok=False, err='not configured')
    (state/'digests.json').write_text(json.dumps({'digests': {'ai': {'chat': 'tg:900'}}}))
    start = begin('test1', 'tg:1', 'tg:2')
    rd = files(start)
    assert oct(os.stat(rd).st_mode & 0o777) == '0o700' and oct(os.stat(state).st_mode & 0o777) == '0o700'
    old = start['sources']['tg:1']
    batch = {'run_id':'test1', 'digest':'ai', 'chat':'tg:900', 'cutoff':'2026-10-21T18:00:00+00:00', 'report':str(rd/'report.md'), 'sources':{
        'tg:1':{'expected':old,'complete':True,'timestamp':'2026-10-21T17:00:00+00:00','message_id':5,'archive':str(rd/'archive.json')},
        'tg:2':{'complete':False}}}
    stage(batch)
    s = run('show', '--digest', 'ai'); assert s['sources']['tg:1'] == old and 'test1' in s['pending']
    stage(batch, ok=False, err='already pending')
    begin('overlap', 'tg:1'); stage(dict(batch, run_id='overlap'), ok=False, err='inside')
    # only the owner-configured chat may begin or replay this digest
    begin('x', 'tg:1', chat='tg:666', ok=False, err='not authorized')
    begin('x', 'tg:1', digest='other', ok=False, err='not configured')
    stage(dict(batch, run_id='overlap', chat='tg:666'), ok=False, err='chat')
    # delivery evidence must match report and chat
    commit('test1', str(rd/'report.md'), chat='tg:666', ok=False, err='chat')
    commit('test1', str(rd/'other.md'), ok=False, err='report')
    commit('nope', str(rd/'report.md'), ok=False, err='unknown run_id')
    commit('test1', str(rd/'report.md'))
    s = run('show', '--digest', 'ai'); assert s['sources']['tg:1']['message_id'] == 5 and s['sources']['tg:2']['message_id'] is None
    assert not s['pending'] and (state/'committed'/'ai'/'test1.json').is_file()
    # pending report with no eligible source is still returned by begin
    rd2 = files(begin('empty', 'tg:2'))
    stage(dict(batch, run_id='empty', report=str(rd2/'report.md'), sources={'tg:2':{'complete':False}}))
    assert 'empty' in begin('next', 'tg:1')['pending']
    # owner moves the digest to another chat: a report staged for the old chat is never committed
    (state/'digests.json').write_text(json.dumps({'digests': {'ai': {'chat': 'tg:901'}}}))
    commit('empty', str(rd2/'report.md'), ok=False, err='no longer authorized')
    (state/'digests.json').write_text(json.dumps({'digests': {'ai': {'chat': 'tg:900'}}}))
    commit('empty', str(rd2/'report.md'))
    # stale, regression, future, same-second
    rd3 = files(begin('r', 'tg:1'))
    b = dict(batch, run_id='r', report=str(rd3/'report.md'))
    b['sources'] = {'tg:1': dict(batch['sources']['tg:1'], archive=str(rd3/'archive.json'))}
    stage(b, ok=False, err='stale')
    entry = dict(b['sources']['tg:1'], expected=run('show','--digest','ai')['sources']['tg:1'], message_id=4)
    stage(dict(b, sources={'tg:1':entry}), ok=False, err='advance')
    entry.update(message_id=6, timestamp='2026-10-22T17:00:00+00:00')
    stage(dict(b, sources={'tg:1':entry}), ok=False, err='cutoff')
    entry.update(message_id=6, timestamp='2026-10-21T17:00:00+00:00')
    stage(dict(b, sources={'tg:1':entry}))
    commit('r', str(rd3/'report.md'))
    assert run('show','--digest','ai')['sources']['tg:1']['message_id'] == 6
    # missing report, report outside the run dir
    rd4 = files(begin('m', 'tg:1'))
    stage(dict(b, run_id='m', report=str(rd4/'missing')), ok=False, err='report')
    (root/'outside.md').write_text('x'); stage(dict(b, run_id='m', report=str(root/'outside.md')), ok=False, err='inside')
    # invalid input -> JSON error, never a traceback
    run('begin','--digest','ai','--chat','tg:900','--run-id','z','--bootstrap','yesterday','tg:1', ok=False, err='bootstrap')
    run('begin','--digest','ai','--chat','tg:900','--run-id','z','--bootstrap','2026-10-20T00:00:00','tg:1', ok=False, err='timezone')
    run('begin','--digest','../x','--chat','tg:900','--run-id','z','--bootstrap','2026-10-20T00:00:00Z','tg:1', ok=False, err='unsafe')
    (root/'batch.json').write_text('{not json'); run('stage','--digest','ai',str(root/'batch.json'), ok=False, err='invalid JSON')
    stage([], ok=False, err='object'); stage(dict(b, run_id='../evil'), ok=False, err='unsafe')
    stage(dict(b, run_id='m', report=str(rd4/'report.md'), cutoff='soon'), ok=False, err='cutoff')
    run('stage','--digest','ai',str(root/'nope.json'), ok=False, err='not found')
    run('frobnicate', ok=False)
    # 1.0.x state migrates into digest "default"
    v1 = root/'v1'; v1.mkdir(); (v1/'digests.json').write_text(json.dumps({'digests': {'default': {'chat': 'tg:900'}}})); (v1/'bookmarks.json').write_text(json.dumps({'version':1,'sources':{'tg:1':old},'pending':{}}))
    p = subprocess.run([sys.executable, str(script), '--state-dir', str(v1), 'show', '--digest', 'default'], capture_output=True, text=True)
    assert json.loads(p.stdout)['sources']['tg:1'] == old
print('PASS: owner-configured chats only, chat change blocks old pending, private run dirs, delivery match, unknown run_id, pending replay without sources, '
      'stale cursor, regression, cutoff, same-second IDs, report location, JSON errors, v1 migration')

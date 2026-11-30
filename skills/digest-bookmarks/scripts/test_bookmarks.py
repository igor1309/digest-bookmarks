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
    def run(*args, ok=True, err=None, sd=None):
        p = subprocess.run([sys.executable, str(script), '--state-dir', str(sd or state), *args], capture_output=True, text=True)
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        assert 'Traceback' not in p.stderr, p.stderr
        out = json.loads(p.stdout)
        if err: assert err in out['error'], (err, out)
        return out
    def conf(chat='tg:900', sd=None, name='ai'):
        (sd or state).mkdir(exist_ok=True)
        ((sd or state)/'digests.json').write_text(json.dumps({'digests': {name: {'chat': chat}}}))
    def begin(run_id, *sources, chat='tg:900', digest='ai', ok=True, err=None, sd=None):
        return run('begin', '--digest', digest, '--chat', chat, '--run-id', run_id,
                   '--bootstrap', '2026-10-20T00:00:00+03:00', *sources, ok=ok, err=err, sd=sd)
    def prepared(run_id, *sources):
        """begin + report and archive in run_dir; returns a batch skeleton with the frozen cutoff."""
        b = begin(run_id, *sources)
        rd = Path(b['run_dir'])
        (rd/'report.md').write_text('A durable digest'); (rd/'archive.json').write_text('[]')
        return b, rd, {'run_id': run_id, 'digest': 'ai', 'chat': 'tg:900', 'cutoff': b['cutoff'],
                       'report': str(rd/'report.md'), 'sources': {}}
    def src(b, rd, source, mid, ts='2026-10-21T17:00:00+00:00'):
        return {'expected': b['sources'][source], 'complete': True, 'timestamp': ts,
                'message_id': mid, 'archive': str(rd/'archive.json')}
    def stage(batch, ok=True, err=None, digest='ai'):
        (root/'batch.json').write_text(json.dumps(batch))
        return run('stage', '--digest', digest, str(root/'batch.json'), ok=ok, err=err)
    def commit(run_id, report, chat='tg:900', ok=True, err=None):
        return run('commit', '--digest', 'ai', run_id, '--delivered-chat', chat, '--delivered-report', report,
                   '--delivery-evidence', 'test-only fixture', ok=ok, err=err)
    def show():
        return run('show', '--digest', 'ai')

    # nothing runs before the owner configures the digest; only its chat is allowed
    begin('t0', 'tg:1', ok=False, err='not configured')
    conf()
    begin('t0', 'tg:1', chat='tg:666', ok=False, err='not authorized')
    begin('t0', 'tg:1', digest='other', ok=False, err='not configured')

    b, rd, batch = prepared('test1', 'tg:1', 'tg:2')
    assert oct(os.stat(rd).st_mode & 0o777) == '0o700' and oct(os.stat(state).st_mode & 0o777) == '0o700'
    old = b['sources']['tg:1']
    batch['sources'] = {'tg:1': src(b, rd, 'tg:1', 5), 'tg:2': {'complete': False}}
    # cutoff must be the one begin froze; chat must be the configured one
    stage(dict(batch, cutoff='2099-01-01T00:00:00+00:00'), ok=False, err='frozen by begin')
    stage(dict(batch, chat='tg:666'), ok=False, err='chat')
    stage(dict(batch, run_id='never-begun'), ok=False, err='not begun')
    stage(batch)
    s = show(); assert s['sources']['tg:1'] == old and 'test1' in s['pending']
    stage(batch, ok=False, err='already pending')
    # run ids are single-use
    begin('test1', 'tg:1', ok=False, err='already used')
    # a second run may not stage a source that is still pending
    b2, rd2, batch2 = prepared('overlap', 'tg:1')
    stage(dict(batch2, sources={'tg:1': src(b2, rd2, 'tg:1', 5)}), ok=False, err='resolve older pending')
    # report and archives must be inside this run's folder
    stage(dict(batch2, report=str(rd/'report.md')), ok=False, err='inside')
    # delivery evidence must name this report and chat
    commit('test1', str(rd/'report.md'), chat='tg:666', ok=False, err='chat')
    commit('test1', str(rd/'other.md'), ok=False, err='report')
    commit('nope', str(rd/'report.md'), ok=False, err='unknown run_id')
    commit('test1', str(rd/'report.md'))
    s = show(); assert s['sources']['tg:1']['message_id'] == 5 and s['sources']['tg:2']['message_id'] is None
    assert not s['pending'] and (state/'committed'/'ai'/'test1.json').is_file()
    begin('test1', 'tg:1', ok=False, err='already used')

    # a pending report that advances no source is still returned by begin
    b3, rd3, batch3 = prepared('empty', 'tg:2')
    stage(dict(batch3, sources={'tg:2': {'complete': False}}))
    assert 'empty' in begin('next', 'tg:1')['pending']
    commit('empty', str(rd3/'report.md'))

    # owner moves the digest to another chat: the old report can't be committed, drop unblocks it
    b4, rd4, batch4 = prepared('moved', 'tg:1')
    stage(dict(batch4, sources={'tg:1': src(b4, rd4, 'tg:1', 6)}))
    conf('tg:901')
    commit('moved', str(rd4/'report.md'), chat='tg:901', ok=False, err='no longer authorized')
    run('drop', '--digest', 'ai', 'moved', '--reason', '', ok=False, err='reason')
    run('drop', '--digest', 'ai', 'moved', '--reason', 'chat changed by owner')
    s = show(); assert not s['pending'] and s['sources']['tg:1']['message_id'] == 5  # not advanced
    assert (state/'committed'/'ai'/'moved.dropped.json').is_file()
    begin('moved', 'tg:1', chat='tg:901', ok=False, err='already used')
    conf()

    # stale, regression, future, same-second
    b5, rd5, batch5 = prepared('r', 'tg:1')
    stage(dict(batch5, sources={'tg:1': dict(src(b5, rd5, 'tg:1', 6), expected=old)}), ok=False, err='stale')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 4)}), ok=False, err='advance')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6, '2099-01-01T00:00:00+00:00')}), ok=False, err='cutoff')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6, '2026-10-01T00:00:00+00:00')}), ok=False, err='regression')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6)}))
    commit('r', str(rd5/'report.md'))
    assert show()['sources']['tg:1']['message_id'] == 6

    # missing report, report outside the run dir
    b6, rd6, batch6 = prepared('m', 'tg:1')
    stage(dict(batch6, report=str(rd6/'missing')), ok=False, err='report')
    (root/'outside.md').write_text('x'); stage(dict(batch6, report=str(root/'outside.md')), ok=False, err='inside')

    # invalid input -> JSON error, never a traceback
    run('begin','--digest','ai','--chat','tg:900','--run-id','z','--bootstrap','yesterday','tg:1', ok=False, err='bootstrap')
    run('begin','--digest','ai','--chat','tg:900','--run-id','z','--bootstrap','2026-10-20T00:00:00','tg:1', ok=False, err='timezone')
    run('begin','--digest','../x','--chat','tg:900','--run-id','z','--bootstrap','2026-10-20T00:00:00Z','tg:1', ok=False, err='unsafe')
    (root/'batch.json').write_text('{not json'); run('stage','--digest','ai',str(root/'batch.json'), ok=False, err='invalid JSON')
    stage([], ok=False, err='object'); stage(dict(batch6, run_id='../evil'), ok=False, err='unsafe')
    stage(dict(batch6, cutoff='soon'), ok=False, err='cutoff')
    run('stage','--digest','ai',str(root/'nope.json'), ok=False, err='not found')
    run('frobnicate', ok=False)
    # corrupt state -> JSON error
    bad = root/'bad'; conf(sd=bad)
    (bad/'bookmarks.json').write_text(json.dumps({'version': 2, 'digests': {'ai': {'sources': [], 'pending': {}}}}))
    begin('c', 'tg:1', sd=bad, ok=False)

    # 1.0.x state: cursors kept as digest "default"; an old pending report can be dropped, not crash
    v1 = root/'v1'; conf(sd=v1, name='default')
    (v1/'bookmarks.json').write_text(json.dumps({'version': 1, 'sources': {'tg:1': old},
        'pending': {'old1': {'report': '/x/report.md', 'cutoff': '2026-10-21T18:00:00+00:00', 'sources': {}}}}))
    s = run('show', '--digest', 'default', sd=v1); assert s['sources']['tg:1'] == old and 'old1' in s['pending']
    run('commit', '--digest', 'default', 'old1', '--delivered-chat', 'tg:900', '--delivered-report', '/x/report.md',
        '--delivery-evidence', 'x', sd=v1, ok=False, err='no longer authorized')
    run('drop', '--digest', 'default', 'old1', '--reason', 'pre-1.2 report', sd=v1)
print('PASS: owner-configured chats, frozen cutoff, single-use run ids, drop after chat change, private run dirs, '
      'delivery match, pending replay without sources, overlap, stale cursor, regression, cutoff, same-second IDs, '
      'report location, JSON errors incl. corrupt state, v1 migration with pending')

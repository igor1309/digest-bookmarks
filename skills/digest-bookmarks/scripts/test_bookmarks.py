import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

script = Path(__file__).with_name('bookmarks.py')
# production always runs Iva's own `iva` from PATH: no environment override of the command
assert script.read_text().count('os.environ') == 1 and "['iva', 'post'" in script.read_text()
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    sdir = lambda n: root/n/'plugin-data'/'digest-bookmarks'  # the plugin folder under ASSISTANT_DATA_DIR=root/n
    state = sdir('state')
    # fake `iva`: logs its arguments, keeps stdin, acknowledges unless fake_noack exists, exits with the code in fake_exit
    fake = root/'iva'; calls = root/'calls'; sent = root/'sent'; fake_exit = root/'fake_exit'; fake_exit.write_text('0')
    fake.write_text('#!/bin/sh\necho "$@" >> ' + str(calls) + '\ncat > ' + str(sent) + '\n[ -e ' + str(root/'fake_noack')
                    + ' ] || echo "Rich post sent to $5"\nexit $(cat ' + str(fake_exit) + ')\n')
    fake.chmod(0o755)
    env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"])
    def run(*args, ok=True, err=None, sd=None):
        p = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                           env=dict(env, ASSISTANT_DATA_DIR=str((sd or state).parent.parent)))
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        assert 'Traceback' not in p.stderr, p.stderr
        out = json.loads(p.stdout)
        if err: assert err in out['error'], (err, out)
        return out
    def conf(chat='-100900', sd=None, name='ai'):
        (sd or state).mkdir(parents=True, exist_ok=True)
        ((sd or state)/'digests.json').write_text(json.dumps({'digests': {name: {'chat': chat}}}))
    def begin(run_id, *sources, chat='-100900', digest='ai', ok=True, err=None, sd=None):
        return run('begin', '--digest', digest, '--chat', chat, '--run-id', run_id,
                   '--bootstrap', '2026-10-20T00:00:00+03:00', *sources, ok=ok, err=err, sd=sd)
    def prepared(run_id, *sources):
        """begin + report and archive in run_dir; returns a batch skeleton with the frozen cutoff."""
        b = begin(run_id, *sources)
        rd = Path(b['run_dir'])
        (rd/'report.md').write_text('A durable digest'); (rd/'archive.json').write_text('[]')
        return b, rd, {'run_id': run_id, 'digest': 'ai', 'chat': '-100900', 'cutoff': b['cutoff'],
                       'report': str(rd/'report.md'), 'sources': {}}
    def src(b, rd, source, mid, ts='2026-10-21T17:00:00+00:00'):
        return {'expected': b['sources'][source], 'complete': True, 'timestamp': ts,
                'message_id': mid, 'archive': str(rd/'archive.json')}
    def stage(batch, ok=True, err=None, digest='ai'):
        (root/'batch.json').write_text(json.dumps(batch))
        return run('stage', '--digest', digest, str(root/'batch.json'), ok=ok, err=err)
    def deliver(run_id, report=None, ok=True, err=None, sd=None, digest='ai'):
        return run('deliver', '--digest', digest, run_id, ok=ok, err=err, sd=sd)
    def show():
        return run('show', '--digest', 'ai')

    # nothing runs before the owner configures the digest; only its chat is allowed
    begin('t0', 'tg:1', ok=False, err='not configured')
    conf()
    begin('t0', 'tg:1', chat='-100666', ok=False, err='not authorized')
    begin('t0', 'tg:1', digest='other', ok=False, err='not configured')

    b, rd, batch = prepared('test1', 'tg:1', 'tg:2')
    assert oct(os.stat(rd).st_mode & 0o777) == '0o700' and oct(os.stat(state/'runs').st_mode & 0o777) == '0o700'
    assert oct(os.stat(state/'bookmarks.json').st_mode & 0o777) == '0o600'
    assert Path(b['run_dir']).is_absolute()
    old = b['sources']['tg:1']
    batch['sources'] = {'tg:1': src(b, rd, 'tg:1', 5), 'tg:2': {'complete': False}}
    # cutoff must be the one begin froze; chat must be the configured one
    stage(dict(batch, cutoff='2099-01-01T00:00:00+00:00'), ok=False, err='frozen by begin')
    stage(dict(batch, chat='-100666'), ok=False, err='chat')
    stage(dict(batch, run_id='never-begun'), ok=False, err='not begun')
    # two runs begun before either staged: the second may not stage a source the first holds
    b2, rd2, batch2 = prepared('overlap', 'tg:1')
    stage(batch)
    stage(dict(batch2, sources={'tg:1': src(b2, rd2, 'tg:1', 5)}), ok=False, err='resolve older pending')
    # report and archives must be inside this run's folder
    stage(dict(batch2, report=str(rd/'report.md')), ok=False, err='inside')
    # the staged snapshot is what gets sent: editing report.md afterwards changes nothing
    (rd/'report.md').write_text('edited after stage')
    s = show(); assert s['sources']['tg:1'] == old and 'test1' in s['pending']
    stage(batch, ok=False, err='already pending')
    # run ids are single-use
    begin('test1', 'tg:1', ok=False, err='already used')
    # while a report is pending, begin starts no run and only returns the pending ones
    w = begin('waiting', 'tg:1'); assert w['run_dir'] is None and 'test1' in w['pending']
    # delivery goes through iva post to the configured chat; a failed send keeps the report pending
    deliver('nope', ok=False, err='unknown run_id')
    fake_exit.write_text('1'); deliver('test1', ok=False, err='not acknowledged')
    s = show(); assert 'test1' in s['pending'] and s['sources']['tg:1'] == old
    assert s['pending']['test1']['attempts'][-1]['exit'] == 1
    # exit 0 without the acknowledgement line does not advance either
    fake_exit.write_text('0'); (root/'fake_noack').write_text(''); deliver('test1', ok=False, err='not acknowledged')
    assert show()['sources']['tg:1'] == old; (root/'fake_noack').unlink()
    assert not Path(show()['pending']['test1']['report']).is_absolute()  # survives a move of the data dir
    deliver('test1')
    assert calls.read_text().splitlines()[-1] == 'post --md-file - --chat -100900'
    assert sent.read_text() == 'A durable digest'  # verified bytes go on stdin
    assert (rd/'.staged-report.md').read_text() == 'A durable digest'
    assert json.loads((state/'committed'/'ai'/'test1.json').read_text())['delivery']['exit'] == 0
    s = show(); assert s['sources']['tg:1']['message_id'] == 5 and s['sources']['tg:2']['message_id'] is None
    assert not s['pending'] and (state/'committed'/'ai'/'test1.json').is_file()
    begin('test1', 'tg:1', ok=False, err='already used')

    # a pending report that advances no source is still returned by begin
    b3, rd3, batch3 = prepared('empty', 'tg:2')
    stage(dict(batch3, sources={'tg:2': {'complete': False}}))
    nx = begin('next', 'tg:1'); assert nx['run_dir'] is None and 'empty' in nx['pending']
    deliver('empty', str(rd3/'report.md'))

    # a tampered snapshot is never sent
    bt, rdt, batcht = prepared('tamper', 'tg:2'); stage(batcht)
    (rdt/'.staged-report.md').write_text('tampered'); deliver('tamper', ok=False, err='changed')
    run('drop', '--digest', 'ai', 'tamper', '--reason', 'test')
    # destination changed between begin and stage: refused
    bd, rdd, batchd = prepared('dest', 'tg:2')
    (state/'digests.json').write_text(json.dumps({'digests': {'ai': {'chat': '-100900', 'thread': 5}}}))
    stage(batchd, ok=False, err='destination changed')
    conf()
    # owner moves the digest to another chat: the old report can't be committed, drop unblocks it
    b4, rd4, batch4 = prepared('moved', 'tg:1')
    stage(dict(batch4, sources={'tg:1': src(b4, rd4, 'tg:1', 6)}))
    conf('-100901')
    n = len(calls.read_text().splitlines())
    deliver('moved', ok=False, err='no longer the configured one')
    assert len(calls.read_text().splitlines()) == n  # nothing sent to either chat
    run('drop', '--digest', 'ai', 'moved', '--reason', '', ok=False, err='reason')
    run('drop', '--digest', 'ai', 'moved', '--reason', 'chat changed by owner')
    s = show(); assert not s['pending'] and s['sources']['tg:1']['message_id'] == 5  # not advanced
    assert (state/'committed'/'ai'/'moved.dropped.json').is_file()
    begin('moved', 'tg:1', chat='-100901', ok=False, err='already used')
    conf()

    # stale, regression, future, same-second
    b5, rd5, batch5 = prepared('r', 'tg:1')
    stage(dict(batch5, sources={'tg:1': dict(src(b5, rd5, 'tg:1', 6), expected=old)}), ok=False, err='stale')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 4)}), ok=False, err='advance')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6, '2099-01-01T00:00:00+00:00')}), ok=False, err='cutoff')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6, '2026-10-01T00:00:00+00:00')}), ok=False, err='regression')
    stage(dict(batch5, sources={'tg:1': src(b5, rd5, 'tg:1', 6)}))
    deliver('r', str(rd5/'report.md'))
    assert show()['sources']['tg:1']['message_id'] == 6

    # missing report, report outside the run dir
    b6, rd6, batch6 = prepared('m', 'tg:1')
    stage(dict(batch6, report=str(rd6/'missing')), ok=False, err='report')
    (root/'outside.md').write_text('x'); stage(dict(batch6, report=str(root/'outside.md')), ok=False, err='inside')

    # invalid input -> JSON error, never a traceback
    run('begin','--digest','ai','--chat','-100900','--run-id','z','--bootstrap','yesterday','tg:1', ok=False, err='bootstrap')
    run('begin','--digest','ai','--chat','-100900','--run-id','z','--bootstrap','2026-10-20T00:00:00','tg:1', ok=False, err='timezone')
    run('begin','--digest','../x','--chat','-100900','--run-id','z','--bootstrap','2026-10-20T00:00:00Z','tg:1', ok=False, err='unsafe')
    (root/'batch.json').write_text('{not json'); run('stage','--digest','ai',str(root/'batch.json'), ok=False, err='invalid JSON')
    stage([], ok=False, err='object'); stage(dict(batch6, run_id='../evil'), ok=False, err='unsafe')
    stage(dict(batch6, cutoff='soon'), ok=False, err='cutoff')
    run('stage','--digest','ai',str(root/'nope.json'), ok=False, err='not found')
    run('frobnicate', ok=False)
    # corrupt state -> JSON error
    bad = sdir('bad'); conf(sd=bad)
    (bad/'bookmarks.json').write_text(json.dumps({'version': 2, 'digests': {'ai': {'sources': [], 'pending': {}}}}))
    begin('c', 'tg:1', sd=bad, ok=False)

    # an existing folder's mode is never changed
    own = sdir('own'); own.mkdir(parents=True, mode=0o755); os.chmod(own, 0o755); conf(sd=own)
    begin('p1', 'tg:1', sd=own); assert oct(os.stat(own).st_mode & 0o777) == '0o755'
    # relative state dir still yields an absolute run_dir
    p = subprocess.run([sys.executable, str(script), 'begin', '--digest', 'ai', '--chat', '-100900',
        '--run-id', 'rel1', '--bootstrap', '2026-10-20T00:00:00Z', 'tg:1'], capture_output=True, text=True, cwd=root,
        env=dict(env, ASSISTANT_DATA_DIR='own'))
    assert Path(json.loads(p.stdout)['run_dir']).is_absolute(), p.stdout
    # show without --digest lists only configured digests
    (own/'bookmarks.json').write_text(json.dumps(dict(json.loads((own/'bookmarks.json').read_text()),
        digests=dict(json.loads((own/'bookmarks.json').read_text())['digests'], ghost={'sources': {}, 'pending': {}}))))
    assert list(run('show', sd=own)['digests']) == ['ai']

    # forum topic from the config is passed as --thread-id; oversized report refused at stage
    (state/'digests.json').write_text(json.dumps({'digests': {'ai': {'chat': '-100900', 'thread': 42}}}))
    b7, rd7, batch7 = prepared('topic', 'tg:2')
    (rd7/'big.md').write_text('x' * 32769)
    stage(dict(batch7, report=str(rd7/'big.md')), ok=False, err='longer than')
    stage(batch7); deliver('topic')
    assert calls.read_text().splitlines()[-1].endswith('--chat -100900 --thread-id 42')
    conf()
    # iva missing: JSON error, report stays pending
    b8, rd8, batch8 = prepared('noiva', 'tg:2'); stage(batch8)
    saved = env['PATH']; env['PATH'] = str(root/'empty-path')
    deliver('noiva', ok=False, err='could not run iva'); env['PATH'] = saved
    assert 'noiva' in show()['pending']; run('drop', '--digest', 'ai', 'noiva', '--reason', 'test')

    # after 3 failed attempts deliver stops; the owner fixes the cause or drops
    b9, rd9, batch9 = prepared('stuck', 'tg:2'); stage(batch9); fake_exit.write_text('1')
    for _ in range(3): deliver('stuck', ok=False, err='not acknowledged')
    n = len(calls.read_text().splitlines())
    deliver('stuck', ok=False, err='attempts made'); assert len(calls.read_text().splitlines()) == n
    # the owner can allow one more attempt after the limit
    fake_exit.write_text('1'); deliver('stuck', ok=False, err='--owner-retry')
    fake_exit.write_text('0'); n = len(calls.read_text().splitlines())
    run('deliver', '--digest', 'ai', 'stuck', '--owner-retry'); assert len(calls.read_text().splitlines()) == n + 1
    # reports are text only: images and tg-widget blocks refused, links fine; symlinks and non-UTF-8 refused
    b10, rd10, batch10 = prepared('img', 'tg:2')
    for bad_report, why in [('![x](/tmp/a.png)', 'image'), ('![x](https://e.com/a.png)', 'image'),
                            ('<img src="https://e.com/a.png">', 'image'), ('a\n```tg-widget\n{}\n```\n', 'tg-widget')]:
        (rd10/'report.md').write_text(bad_report); stage(batch10, ok=False, err=why)
    (rd10/'report.md').write_bytes(b'\xff'); stage(batch10, ok=False, err='UTF-8')
    (root/'outside.md').write_text('secret'); (rd10/'report.md').unlink(); (rd10/'report.md').symlink_to(root/'outside.md')
    stage(batch10, ok=False, err='inside'); (rd10/'report.md').unlink()
    (rd10/'real.md').write_text('x'); (rd10/'report.md').symlink_to(rd10/'real.md')
    stage(batch10, ok=False, err='regular file'); (rd10/'report.md').unlink()
    os.mkfifo(rd10/'report.md'); stage(batch10, ok=False, err='regular file'); (rd10/'report.md').unlink()
    (rd10/'report.md').write_text('[link](https://e.com)'); stage(batch10); deliver('img')
    assert sent.read_text() == '[link](https://e.com)'
    # a receipt saved before the crash moves the cursors without sending again
    b11, rd11, batch11 = prepared('crash', 'tg:1')
    stage(dict(batch11, sources={'tg:1': src(b11, rd11, 'tg:1', 50)}))
    pend = json.loads((state/'bookmarks.json').read_text())['digests']['ai']['pending']['crash']
    (state/'committed'/'ai'/'crash.json').write_text(json.dumps(dict(pend, delivery={'exit': 0})))
    n = len(calls.read_text().splitlines())
    out = deliver('crash'); assert out['recovered_from_receipt'] and len(calls.read_text().splitlines()) == n
    assert show()['sources']['tg:1']['message_id'] == 50 and not show()['pending']
    # a receipt for other bytes is not trusted
    b12, rd12, batch12 = prepared('crash2', 'tg:2'); stage(batch12)
    (state/'committed'/'ai'/'crash2.json').write_text(json.dumps({'sha256': 'x', 'delivery': {'exit': 0}}))
    deliver('crash2', ok=False, err='receipt does not match'); run('drop', '--digest', 'ai', 'crash2', '--reason', 'test')
    # no state-dir override: production state is always the owner's plugin folder
    run('--state-dir', str(root), 'show', ok=False)
    # a chat that could read as a CLI flag is refused
    conf('--allow-upload')
    run('begin', '--digest', 'ai', '--chat=--allow-upload', '--run-id', 'flag', '--bootstrap', '2026-10-20T00:00:00Z', 'tg:1',
        ok=False, err='Telegram chat id'); conf()

    # 1.0.x state: cursors kept as digest "default"; an old pending report can be dropped, not crash
    v1 = sdir('v1'); conf(sd=v1, name='default')
    (v1/'bookmarks.json').write_text(json.dumps({'version': 1, 'sources': {'tg:1': old},
        'pending': {'old1': {'report': '/x/report.md', 'cutoff': '2026-10-21T18:00:00+00:00', 'sources': {}}}}))
    s = run('show', '--digest', 'default', sd=v1); assert s['sources']['tg:1'] == old and 'old1' in s['pending']
    deliver('old1', sd=v1, digest='default', ok=False, err='no longer the configured one')
    run('drop', '--digest', 'default', 'old1', '--reason', 'pre-1.2 report', sd=v1)
print('PASS: owner-configured chats, frozen cutoff, single-use run ids, drop after chat change, private run dirs, '
      'delivery only via iva post to the configured chat/topic, failed send stays pending, pending replay without sources, overlap, stale cursor, regression, cutoff, same-second IDs, '
      'report location, JSON errors incl. corrupt state, v1 migration with pending')

import json
import subprocess
import sys
import tempfile
from pathlib import Path

script = Path(__file__).with_name('bookmarks.py')
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    def run(*args, ok=True):
        p = subprocess.run([sys.executable, str(script), '--state-dir', str(root/'state'), *args], capture_output=True, text=True)
        assert (p.returncode == 0) == ok, p.stderr
        return json.loads(p.stdout) if ok else None
    start = run('begin', '--bootstrap', '2026-10-20T00:00:00+03:00', 'tg:1', 'tg:2')
    old = start['sources']['tg:1']
    (root/'report.md').write_text('A durable digest')
    (root/'archive.json').write_text('[]')
    batch = {'run_id':'test1', 'cutoff':'2026-10-21T18:00:00+00:00', 'report':str(root/'report.md'), 'sources':{
        'tg:1':{'expected':old,'complete':True,'timestamp':'2026-10-21T17:00:00+00:00','message_id':5,'archive':str(root/'archive.json')},
        'tg:2':{'complete':False}}}
    def stage(b, ok=True):
        (root/'batch.json').write_text(json.dumps(b)); return run('stage',str(root/'batch.json'),ok=ok)
    stage(batch)
    s = run('show'); assert s['sources']['tg:1'] == old and 'test1' in s['pending']
    stage(batch,ok=False)  # no duplicate pending
    b = dict(batch,run_id='overlap'); stage(b,ok=False)
    run('commit','test1','--delivery-evidence','test-only verified fixture')
    s = run('show'); assert s['sources']['tg:1']['message_id'] == 5 and s['sources']['tg:2']['message_id'] is None
    assert not s['pending']
    b = dict(batch,run_id='stale'); stage(b,ok=False)
    entry = dict(batch['sources']['tg:1'],expected=s['sources']['tg:1'],message_id=4)
    stage(dict(batch,run_id='regression',sources={'tg:1':entry}),ok=False)
    entry.update(message_id=6,timestamp='2026-10-22T17:00:00+00:00')
    stage(dict(batch,run_id='future',sources={'tg:1':entry}),ok=False)
    entry.update(message_id=6,timestamp='2026-10-21T17:00:00+00:00')
    stage(dict(batch,run_id='same-second',sources={'tg:1':entry}))
    run('commit','same-second','--delivery-evidence','test-only delivery fixture')
    assert run('show')['sources']['tg:1']['message_id'] == 6
    stage(dict(batch,run_id='missing-report',report=str(root/'missing')),ok=False)
    b = dict(batch,run_id='empty',sources={'tg:2':{'expected':old,'complete':True,'archive':str(root/'archive.json'),'message_id':None}})
    stage(b); run('commit','empty','--delivery-evidence','test-only fixture')
    assert run('show')['sources']['tg:2'] == old
    p = subprocess.run([sys.executable, str(script), '--state-dir', str(root/'state'), 'commit', 'nope', '--delivery-evidence', 'x'], capture_output=True, text=True)
    assert p.returncode != 0 and 'Traceback' not in p.stderr and 'unknown run_id' in json.loads(p.stdout)['error'], (p.stdout, p.stderr)
print('PASS: unknown run_id JSON error, bootstrap, pending recovery, commit, partial isolation, overlap, stale cursor, regression, same-second IDs, cutoff, missing report, empty source')

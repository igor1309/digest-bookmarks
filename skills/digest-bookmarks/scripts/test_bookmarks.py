import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

script = Path(__file__).with_name('bookmarks.py')
src = script.read_text()
# a ledger only: no subprocess, no network, no path arguments
assert 'subprocess' not in src and 'socket' not in src and 'urllib' not in src
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    state = root/'data'/'plugin-data'/'digest-bookmarks'
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'ASSISTANT_DATA_DIR': str(root/'data')}  # nothing else

    def run(*args, stdin='', ok=True, err=None, data=None):
        e = env if data is None else dict(env, ASSISTANT_DATA_DIR=data)
        p = subprocess.run([sys.executable, str(script), *args], input=stdin, capture_output=True, text=True, env=e, cwd=root)
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        assert 'Traceback' not in p.stderr, p.stderr
        out = json.loads(p.stdout)
        if err: assert err in out['error'], (err, out)
        return out
    def begin(run_id, *sources, digest='ai', **kw):
        return run('begin', '--digest', digest, '--run-id', run_id, '--bootstrap', '2026-10-20T00:00:00+03:00', *sources, **kw)
    def commit(run_id, batch, digest='ai', **kw):
        return run('commit', '--digest', digest, '--run-id', run_id, stdin=json.dumps(batch), **kw)
    def entry(b, source, mid, ts='2026-10-21T10:00:00+00:00', complete=True):
        return {'expected': b['sources'][source], 'complete': complete, 'timestamp': ts, 'message_id': mid}

    # first run: bootstrap cursors, frozen cutoff, private state folder
    b = begin('r1', 'tg:1', 'tg:2')
    assert b['sources']['tg:1']['bootstrap'] and oct(os.stat(state).st_mode & 0o777) == '0o700'
    # the cutoff must be the frozen one
    commit('r1', {'cutoff': '2026-10-21T00:00:00+00:00', 'sources': {}}, ok=False, err='cutoff')
    out = commit('r1', {'cutoff': b['cutoff'], 'sources': {'tg:1': entry(b, 'tg:1', 5), 'tg:2': entry(b, 'tg:2', 9, complete=False)}})
    assert out['advanced'] == ['tg:1']
    s = run('show', '--digest', 'ai')['sources']
    assert s['tg:1']['message_id'] == 5 and s['tg:2']['message_id'] is None  # partial source stays
    # a committed run cannot be committed again; a replaced run cannot be committed
    commit('r1', {'cutoff': b['cutoff'], 'sources': {}}, ok=False, err='not the open run')
    b2 = begin('r2', 'tg:1'); b3 = begin('r3', 'tg:1')
    commit('r2', {'cutoff': b2['cutoff'], 'sources': {}}, ok=False, err='not the open run')
    # invariants: stale cursor, regression, non-advancing id, newer than cutoff, unknown source
    for bad, why in [({'expected': {'timestamp': 'x'}, 'complete': True, 'timestamp': '2026-10-21T11:00:00Z', 'message_id': 6}, 'stale'),
                     (entry(b3, 'tg:1', 6, ts='2026-10-21T09:00:00+00:00'), 'regression'),
                     (entry(b3, 'tg:1', 5, ts='2026-10-21T11:00:00+00:00'), 'advance'),
                     (entry(b3, 'tg:1', 6, ts='2999-01-01T00:00:00+00:00'), 'cutoff'),
                     (entry(b3, 'tg:1', True), 'positive'),
                     (entry(b3, 'tg:1', 6, ts='2026-10-21T11:00:00'), 'timezone')]:
        commit('r3', {'cutoff': b3['cutoff'], 'sources': {'tg:1': bad}}, ok=False, err=why)
    commit('r3', {'cutoff': b3['cutoff'], 'sources': {'tg:9': {}}}, ok=False, err='not begun')
    # a source known to the digest but not begun in this run cannot move
    commit('r3', {'cutoff': b3['cutoff'], 'sources': {'tg:2': entry(b, 'tg:2', 9)}}, ok=False, err='not begun in this run')
    # empty interval keeps the cursor; same-second ids advance
    commit('r3', {'cutoff': b3['cutoff'], 'sources': {'tg:1': dict(entry(b3, 'tg:1', None))}})
    b4 = begin('r4', 'tg:1')
    commit('r4', {'cutoff': b4['cutoff'], 'sources': {'tg:1': entry(b4, 'tg:1', 6)}})
    assert run('show', '--digest', 'ai')['sources']['tg:1']['message_id'] == 6
    # digests are separate
    bo = begin('o1', 'tg:1', digest='other'); assert bo['sources']['tg:1']['bootstrap']
    # input errors are JSON errors
    run('begin', '--digest', '../x', '--run-id', 'z', '--bootstrap', '2026-10-20T00:00:00Z', 'tg:1', ok=False, err='unsafe')
    run('begin', '--digest', 'ai', '--run-id', 'z', '--bootstrap', 'yesterday', 'tg:1', ok=False, err='bootstrap')
    b5 = begin('r5', 'tg:1')
    run('commit', '--digest', 'ai', '--run-id', 'r5', stdin='not json', ok=False, err='JSON')
    run('commit', '--digest', 'ai', '--run-id', 'r5', stdin='x' * (1 << 20 + 1), ok=False, err='1 MiB')
    run('commit', '--digest', 'nope', '--run-id', 'r5', stdin='{}', ok=False, err='unknown digest')
    run('show', '--digest', 'nope', ok=False, err='unknown digest')
    run('frobnicate', ok=False)
    run('--state-dir', str(root), 'show', ok=False)  # no override of the state folder
    # an existing folder's mode is kept; a relative data dir still works
    own = root/'own'/'plugin-data'/'digest-bookmarks'; own.mkdir(parents=True); os.chmod(own, 0o755)
    begin('p1', 'tg:1', data='own'); assert oct(os.stat(own).st_mode & 0o777) == '0o755'
    # concurrent first runs on an empty data folder: all succeed
    procs = [subprocess.Popen([sys.executable, str(script), 'begin', '--digest', 'c' + str(i), '--run-id', 'x',
             '--bootstrap', '2026-10-20T00:00:00Z', 'tg:1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
             env=dict(env, ASSISTANT_DATA_DIR=str(root/'race'))) for i in range(8)]
    assert all(p.wait() == 0 for p in procs), [p.stdout.read() for p in procs]
    # corrupt state
    bad = root/'bad'/'plugin-data'/'digest-bookmarks'; bad.mkdir(parents=True)
    (bad/'bookmarks.json').write_text('{"version": 3, "digests": {"ai": {"sources": []}}}')
    run('show', data=str(root/'bad'), ok=False, err='unknown state format')
    (bad/'bookmarks.json').write_text('{oops'); run('show', data=str(root/'bad'), ok=False, err='invalid JSON')
    # migration: 1.x and 2.x keep cursors and forget pending reports (which never moved a cursor)
    old = {'timestamp': '2026-10-21T10:00:00+00:00', 'message_id': 5}
    for v, body in [('v1', {'version': 1, 'sources': {'tg:1': old}, 'pending': {'x': {}}}),
                    ('v2', {'version': 2, 'digests': {'default': {'chat': '-1', 'sources': {'tg:1': old}, 'pending': {'x': {}}, 'runs': {}}}})]:
        p = root/v/'plugin-data'/'digest-bookmarks'; p.mkdir(parents=True); (p/'bookmarks.json').write_text(json.dumps(body))
        s = run('show', '--digest', 'default', data=str(root/v)); assert s['sources']['tg:1'] == old and 'pending' not in s
print('PASS: frozen cutoff, one open run per digest, single commit, stale/regression/advance/cutoff checks, partial and empty '
      'sources stay, separate digests, JSON errors, no state-dir override, private folder, corrupt state, 1.x/2.x migration')

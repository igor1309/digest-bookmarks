#!/usr/bin/env python3
"""Per-source digest cursors. A ledger only: it sends nothing, runs nothing, reads no keys and no
paths from its caller. The batch arrives on stdin; state lives in the owner's plugin data folder."""
import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = (Path(os.environ.get('ASSISTANT_DATA_DIR', 'data')) / 'plugin-data' / 'digest-bookmarks').absolute()
SAFE = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_')
SAFE_SOURCE = SAFE | set('@:.')
MAX_BATCH = 1 << 20

class Fail(Exception):
    pass

def safe_id(value, what, chars=SAFE):
    if not isinstance(value, str) or not value or len(value) > 128 or any(c not in chars for c in value):
        raise Fail('unsafe ' + what)
    return value

def stamp(value, what='timestamp'):
    try:
        d = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        raise Fail('invalid ISO ' + what + ': ' + str(value))
    if d.tzinfo is None:
        raise Fail('timezone required in ' + what)
    return d

def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def private_dir(path):
    """Create the folder chain 0700, each new entry synced into its parent. Existing modes are kept."""
    for p in reversed([path, *path.parents]):
        if not p.exists():
            try: p.mkdir(mode=0o700)
            except FileExistsError: continue  # another invocation created it first; its mode is kept
            os.chmod(p, 0o700); fsync_dir(p.parent)

def save(state):
    fd, tmp = tempfile.mkstemp(dir=ROOT, prefix='.write-')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(state, f, ensure_ascii=False, indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, ROOT / 'bookmarks.json'); fsync_dir(ROOT)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

@contextlib.contextmanager
def locked():
    private_dir(ROOT)
    with (ROOT / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield

def load():
    path = ROOT / 'bookmarks.json'
    if not path.exists(): return {'version': 3, 'digests': {}}
    try: state = json.loads(path.read_text())
    except ValueError as e: raise Fail('invalid JSON in bookmarks.json: ' + str(e))
    if not isinstance(state, dict): raise Fail('unknown state format')
    # Older versions: keep cursors, forget reports they left pending. Those never moved a cursor,
    # so their intervals are read again; nothing is lost.
    if state.get('version') == 1:
        state = {'version': 2, 'digests': {'default': {'sources': state.get('sources', {})}}}
    if state.get('version') == 2 and isinstance(state.get('digests'), dict):
        state = {'version': 3, 'digests': {n: {'sources': d.get('sources', {})}
                                           for n, d in state['digests'].items() if isinstance(d, dict)}}
    if state.get('version') != 3 or not isinstance(state.get('digests'), dict):
        raise Fail('unknown state format')
    for d in state['digests'].values():
        if not isinstance(d, dict) or not isinstance(d.get('sources'), dict): raise Fail('unknown state format')
    return state

def read_batch():
    raw = sys.stdin.buffer.read(MAX_BATCH + 1)
    if len(raw) > MAX_BATCH: raise Fail('batch larger than 1 MiB')
    try: batch = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as e: raise Fail('batch on stdin must be JSON: ' + str(e))
    if not isinstance(batch, dict) or not isinstance(batch.get('sources'), dict):
        raise Fail('batch must be an object with sources')
    return batch

def execute(args):
    with locked():
        state = load()
        if args.command == 'show':
            if args.digest:
                d = state['digests'].get(safe_id(args.digest, 'digest'))
                if d is None: raise Fail('unknown digest: ' + args.digest)
                return dict(d, digest=args.digest)
            return state
        name = safe_id(args.digest, 'digest')
        run_id = safe_id(args.run_id, 'run_id')
        if args.command == 'begin':
            stamp(args.bootstrap, 'bootstrap')
            for s in args.sources: safe_id(s, 'source', SAFE_SOURCE)
            d = state['digests'].setdefault(name, {'sources': {}})
            for s in args.sources:
                d['sources'].setdefault(s, {'timestamp': args.bootstrap, 'message_id': None, 'bootstrap': True})
            # One open run per digest: a new begin replaces an unfinished one, whose commit then fails.
            d['run'] = {'run_id': run_id, 'cutoff': dt.datetime.now(dt.timezone.utc).isoformat(),
                        'sources': sorted(set(args.sources))}
            save(state)
            return {'digest': name, 'run_id': run_id, 'cutoff': d['run']['cutoff'],
                    'sources': {s: d['sources'][s] for s in args.sources}}
        # commit: only after the digest was delivered; batch on stdin
        d = state['digests'].get(name)
        if d is None: raise Fail('unknown digest: ' + name)
        run = d.get('run')
        if not run or run['run_id'] != run_id:
            raise Fail('run ' + run_id + ' is not the open run of ' + name + ' (never begun, replaced or already committed)')
        batch = read_batch()
        if batch.get('cutoff') != run['cutoff']: raise Fail('cutoff differs from the one frozen by begin')
        cutoff = stamp(run['cutoff'], 'cutoff')
        moves = {}
        for source, entry in batch['sources'].items():
            if not isinstance(entry, dict): raise Fail('source entry must be an object: ' + source)
            old = d['sources'].get(source)
            if old is None or source not in run.get('sources', []):
                raise Fail('source not begun in this run: ' + source)
            if entry.get('expected') != old: raise Fail('stale cursor for ' + source)
            if entry.get('complete') is not True or entry.get('message_id') is None:
                continue  # partial fetch or empty interval: the cursor stays
            mid = entry['message_id']
            if not isinstance(mid, int) or isinstance(mid, bool) or mid <= 0:
                raise Fail('positive message id required for ' + source)
            when = stamp(entry.get('timestamp'))
            if when > cutoff: raise Fail('item newer than frozen cutoff: ' + source)
            if when < stamp(old['timestamp']): raise Fail('timestamp regression: ' + source)
            if old.get('message_id') is not None and mid <= old['message_id']:
                raise Fail('message id must advance: ' + source)
            moves[source] = {'timestamp': entry['timestamp'], 'message_id': mid, 'run_id': run_id}
        d['sources'].update(moves)
        del d['run']
        save(state)
        return {'committed': run_id, 'digest': name, 'advanced': sorted(moves)}

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Fail(message)

def main():
    p = Parser()
    sub = p.add_subparsers(dest='command', required=True, parser_class=Parser)
    sh = sub.add_parser('show'); sh.add_argument('--digest')
    b = sub.add_parser('begin')
    b.add_argument('--digest', required=True); b.add_argument('--run-id', required=True)
    b.add_argument('--bootstrap', required=True); b.add_argument('sources', nargs='+')
    c = sub.add_parser('commit'); c.add_argument('--digest', required=True); c.add_argument('--run-id', required=True)
    try:
        result = execute(p.parse_args())
    except Fail as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False)); sys.exit(1)
    except Exception as e:  # corrupt state or unexpected input: still a JSON error
        print(json.dumps({'error': type(e).__name__ + ': ' + str(e)}, ensure_ascii=False)); sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()

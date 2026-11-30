#!/usr/bin/env python3
"""Transactional digest state. No network or Telegram writes."""
import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import sys
from pathlib import Path
import tempfile

DEFAULT = Path(os.environ.get('ASSISTANT_DATA_DIR', 'data')) / 'plugin-data' / 'digest-bookmarks'

def stamp(value):
    d = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('timezone required')
    return d

def atomic(path, obj):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.write-')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(dfd)  # make the rename itself durable
        finally: os.close(dfd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

@contextlib.contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield

def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default

def execute(args):
    root = Path(args.state_dir)
    with locked(root):
        path = root / 'bookmarks.json'
        state = read(path, {'version': 1, 'sources': {}, 'pending': {}})
        if args.command == 'show':
            return state
        if args.command == 'begin':
            cutoff = dt.datetime.now(dt.timezone.utc).isoformat()
            sources = {}
            for source in args.sources:
                sources[source] = state['sources'].get(source, {
                    'timestamp': args.bootstrap, 'message_id': None,
                    'bootstrap': True})
            state['sources'].update(sources)
            atomic(path, state)
            return {'cutoff': cutoff, 'sources': sources,
                    'pending': {k:v for k,v in state['pending'].items()
                                if set(args.sources) & set(v['sources'])}}
        if args.command == 'stage':
            batch = read(Path(args.batch), {})
            run_id = batch['run_id']
            if run_id in state['pending']: raise ValueError('run already pending')
            cutoff = stamp(batch['cutoff'])
            report = Path(batch['report'])
            if not report.is_absolute() or not report.is_file() or not report.stat().st_size:
                raise ValueError('durable nonempty absolute report required')
            eligible = {}
            for source, entry in batch['sources'].items():
                if entry.get('complete') is not True:
                    continue  # partial/error source never advances
                archive = Path(entry['archive'])
                if not archive.is_absolute() or not archive.is_file():
                    raise ValueError('existing absolute archive required')
                old = state['sources'].get(source)
                if entry.get('expected') != old:
                    raise ValueError('stale cursor for ' + source)
                mid = entry.get('message_id')
                if mid is None:  # no messages: keep cursor, not the wall-clock cutoff
                    continue
                if not isinstance(mid, int) or isinstance(mid, bool) or mid <= 0:
                    raise ValueError('positive message id required')
                when = stamp(entry['timestamp'])
                if when > cutoff: raise ValueError('item newer than frozen cutoff')
                if old:
                    if when < stamp(old['timestamp']): raise ValueError('timestamp regression')
                    if old.get('message_id') is not None and mid <= old['message_id']:
                        raise ValueError('message id must advance')
                eligible[source] = dict(entry)
            busy = {s for p in state['pending'].values() for s in p['sources']}
            if busy & set(eligible): raise ValueError('resolve older pending report first')
            # Keep even an empty batch: its report may still need recovery.
            state['pending'][run_id] = {'report': str(report), 'cutoff': batch['cutoff'],
                                        'sources': eligible}
            atomic(path, state)
            return {'staged': run_id, 'sources': len(eligible)}
        if args.command == 'commit':
            if not args.delivery_evidence.strip(): raise ValueError('delivery evidence required')
            if args.run_id not in state['pending']: raise ValueError('unknown run_id: ' + args.run_id)
            batch = state['pending'][args.run_id]
            for source, entry in batch['sources'].items():
                if state['sources'].get(source) != entry.get('expected'):
                    raise ValueError('stale pending cursor')
            for source, entry in batch['sources'].items():
                state['sources'][source] = {
                    'timestamp': entry['timestamp'], 'message_id': entry['message_id'],
                    'report': batch['report'], 'archive': entry['archive'],
                    'run_id': args.run_id, 'delivery_evidence': args.delivery_evidence}
            history = root / 'committed'
            history.mkdir(exist_ok=True)
            atomic(history / (args.run_id + '.json'), batch)
            del state['pending'][args.run_id]
            atomic(path, state)
            return {'committed': args.run_id, 'sources': len(batch['sources'])}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--state-dir', default=str(DEFAULT))
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('show')
    b = sub.add_parser('begin'); b.add_argument('--bootstrap', required=True); b.add_argument('sources', nargs='+')
    s = sub.add_parser('stage'); s.add_argument('batch')
    c = sub.add_parser('commit'); c.add_argument('run_id'); c.add_argument('--delivery-evidence', required=True)
    args = p.parse_args()
    if args.command == 'begin': stamp(args.bootstrap)
    if args.command in ('stage', 'commit'):
        run_id = args.run_id if args.command == 'commit' else read(Path(args.batch), {})['run_id']
        if not run_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in run_id):
            p.error('unsafe run_id')
    try:
        result = execute(args)
    except (ValueError, KeyError, TypeError, OSError) as e:
        print(json.dumps({'error': str(e) if not isinstance(e, KeyError) else 'missing field: ' + str(e)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()

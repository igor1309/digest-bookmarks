#!/usr/bin/env python3
"""Transactional digest state. Delivers only through Iva's own `iva post`; no network code of its own."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
import stat
import tempfile

DEFAULT = Path(os.environ.get('ASSISTANT_DATA_DIR', 'data')) / 'plugin-data' / 'digest-bookmarks'
SAFE = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_')
SAFE_CHAT = SAFE | set('@:.')
CHAT_ID = re.compile(r'^(-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{3,31})$')  # never a CLI flag
IMAGE = re.compile(r'!\[|<img\b', re.I)  # text only: no media for Telegram to fetch, no upload
WIDGET = re.compile(r'^[ \t]*(`{3,}|~{3,})[ \t]*tg-widget', re.M)  # Iva splits widgets into separate messages
MAX_ATTEMPTS = 3
MAX_REPORT_CHARS = 32768  # iva post's limit for one rich message
POST_TIMEOUT = 120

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

def private_dir(path):
    """Create a folder 0700. Never changes the mode of a folder that already exists."""
    for parent in reversed([path, *path.parents]):
        if not parent.exists():
            parent.mkdir(mode=0o700)
            os.chmod(parent, 0o700)  # mkdir's mode is masked by umask
            fsync_dir(parent.parent)  # the new entry survives a crash before state refers to it
    return path

def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def durable(path):
    """fsync a file and its folder, so a pending record never points at data lost in a crash."""
    fd = os.open(path, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)
    dfd = os.open(path.parent, os.O_RDONLY)
    try: os.fsync(dfd)
    finally: os.close(dfd)

@contextlib.contextmanager
def locked(root):
    private_dir(root)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield

def read_json(path, default=None):
    if not path.exists():
        if default is None: raise Fail('file not found: ' + str(path))
        return default
    try:
        return json.loads(path.read_text())
    except ValueError as e:
        raise Fail('invalid JSON in ' + str(path) + ': ' + str(e))

def load(root):
    state = read_json(root / 'bookmarks.json', {'version': 2, 'digests': {}})
    if state.get('version') == 1:  # 1.0.x: one unnamed digest; the owner configures 'default'
        state = {'version': 2, 'digests': {'default': {
            'chat': None, 'sources': state.get('sources', {}),
            'pending': {k: dict(v, chat=None) for k, v in state.get('pending', {}).items()}}}}
    if state.get('version') != 2 or not isinstance(state.get('digests'), dict):
        raise Fail('unknown state format')
    return state

def inside(path, folder):
    try:
        path.resolve().relative_to(folder.resolve()); return True
    except ValueError:
        return False

def authorized_chat(root, name):
    """The owner's digests.json is the only source of authorization; the script never writes it."""
    conf = read_json(root / 'digests.json', {})
    entry = conf.get('digests', {}).get(name) if isinstance(conf, dict) else None
    if not isinstance(entry, dict) or not entry.get('chat'):
        raise Fail('digest ' + name + ' is not configured by the owner in ' + str(root / 'digests.json'))
    chat = str(entry['chat'])
    if not CHAT_ID.match(chat):
        raise Fail('configured chat must be a Telegram chat id (digits, optional leading -) or @username')
    thread = entry.get('thread')
    if thread is not None and (not str(thread).isdigit()):
        raise Fail('configured thread must be a numeric forum topic id')
    return chat, (str(thread) if thread is not None else None)

def digest_of(state, root, name, chat=None, create=False):
    allowed, thread = authorized_chat(root, name)
    if chat is not None and chat != allowed:
        raise Fail('chat ' + chat + ' is not authorized for digest ' + name)
    d = state['digests'].get(name)
    if d is None:
        if not create: raise Fail('unknown digest: ' + name)
        d = state['digests'][name] = {'sources': {}, 'pending': {}}
    d.setdefault('runs', {})
    d['chat'] = allowed
    d['thread'] = thread
    return d

def read_regular(path):
    """Read a regular file once, refusing symlinks and special files."""
    try: fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    except OSError: raise Fail('report must be a regular file: ' + str(path))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode): raise Fail('report must be a regular file: ' + str(path))
        with os.fdopen(fd, 'rb', closefd=False) as f: return f.read()
    finally: os.close(fd)

def apply(d, batch, run_id):
    for source, entry in batch['sources'].items():
        d['sources'][source] = {
            'timestamp': entry['timestamp'], 'message_id': entry['message_id'],
            'report': batch['report'], 'archive': entry['archive'], 'run_id': run_id}
    del d['pending'][run_id]

def execute(args):
    root = DEFAULT.absolute()  # always the owner's plugin data folder; no override
    with locked(root):
        path = root / 'bookmarks.json'
        state = load(root)
        if args.command == 'show':
            if args.digest: return digest_of(state, root, safe_id(args.digest, 'digest'))
            conf = read_json(root / 'digests.json', {})
            names = conf.get('digests', {}) if isinstance(conf, dict) else {}
            return {'version': state['version'],
                    'digests': {n: digest_of(state, root, n) for n in state['digests'] if n in names}}
        name = safe_id(args.digest, 'digest')
        if args.command == 'begin':
            chat = safe_id(args.chat, 'chat', SAFE_CHAT)
            run_id = safe_id(args.run_id, 'run_id')
            stamp(args.bootstrap, 'bootstrap')
            for s in args.sources: safe_id(s, 'source', SAFE_CHAT)
            d = digest_of(state, root, name, chat, create=True)
            run_dir = root / 'runs' / name / run_id
            if run_id in d['runs'] or run_id in d['pending'] or run_dir.exists() \
                    or (root / 'committed' / name / (run_id + '.json')).exists() \
                    or (root / 'committed' / name / (run_id + '.dropped.json')).exists():
                raise Fail('run_id already used: ' + run_id)
            if d['pending']:
                # Deliver or drop these first, then begin again: cursors may move, so no run starts now.
                atomic(path, state)
                return {'digest': name, 'run_dir': None, 'pending': d['pending'],
                        'next': 'deliver or drop each pending run, then run begin again'}
            cutoff = dt.datetime.now(dt.timezone.utc).isoformat()
            for source in args.sources:
                d['sources'].setdefault(source, {
                    'timestamp': args.bootstrap, 'message_id': None, 'bootstrap': True})
            private_dir(run_dir)
            # frozen: stage must use exactly this cutoff and destination
            d['runs'][run_id] = {'cutoff': cutoff, 'chat': d['chat'], 'thread': d['thread']}
            atomic(path, state)
            # Every pending report of this digest, also those that advance no source.
            return {'digest': name, 'chat': chat, 'thread': d['thread'], 'cutoff': cutoff,
                    'run_dir': str(run_dir), 'sources': {s: d['sources'][s] for s in args.sources},
                    'pending': {}}
        if args.command == 'stage':
            batch = read_json(Path(args.batch))
            if not isinstance(batch, dict) or not isinstance(batch.get('sources'), dict):
                raise Fail('batch must be an object with sources')
            run_id = safe_id(batch.get('run_id'), 'run_id')
            if batch.get('digest') != name: raise Fail('batch digest does not match --digest')
            d = digest_of(state, root, name)
            if batch.get('chat') != d['chat']: raise Fail('batch chat is not the authorized chat of this digest')
            if run_id in d['pending']: raise Fail('run already pending')
            if run_id not in d['runs']: raise Fail('run was not begun: ' + run_id)
            cutoff = stamp(batch.get('cutoff'), 'cutoff')
            if batch['cutoff'] != d['runs'][run_id]['cutoff']:
                raise Fail('cutoff differs from the one frozen by begin')
            begun = d['runs'][run_id]
            if (begun.get('chat'), begun.get('thread')) != (d['chat'], d['thread']):
                raise Fail('destination changed since begin; begin a new run')
            run_dir = root / 'runs' / name / run_id
            report = Path(str(batch.get('report', '')))
            if not report.is_absolute() or not inside(report, run_dir):
                raise Fail('report inside ' + str(run_dir) + ' required')
            data = read_regular(report)  # read once; these exact bytes are checked, saved and hashed
            try: text = data.decode('utf-8')
            except UnicodeDecodeError: raise Fail('report must be UTF-8 text')
            if not text.strip(): raise Fail('nonempty report required')
            if len(text) > MAX_REPORT_CHARS:
                raise Fail('report longer than ' + str(MAX_REPORT_CHARS) + ' characters; iva post would refuse it')
            if IMAGE.search(text):
                raise Fail('report contains an image; reports are text only (links are fine)')
            if WIDGET.search(text):
                raise Fail('report contains a tg-widget block; Iva would send it as a separate message')
            eligible = {}
            for source, entry in batch['sources'].items():
                if not isinstance(entry, dict): raise Fail('source entry must be an object: ' + source)
                if entry.get('complete') is not True:
                    continue  # partial/error source never advances
                archive = Path(str(entry.get('archive', '')))
                if not archive.is_absolute() or not inside(archive, run_dir) or not archive.is_file():
                    raise Fail('existing archive inside ' + str(run_dir) + ' required for ' + source)
                old = d['sources'].get(source)
                if old is None: raise Fail('source not begun: ' + source)
                if entry.get('expected') != old:
                    raise Fail('stale cursor for ' + source)
                mid = entry.get('message_id')
                if mid is None:  # no messages: keep cursor, not the wall-clock cutoff
                    continue
                if not isinstance(mid, int) or isinstance(mid, bool) or mid <= 0:
                    raise Fail('positive message id required')
                when = stamp(entry.get('timestamp'))
                if when > cutoff: raise Fail('item newer than frozen cutoff')
                if when < stamp(old['timestamp']): raise Fail('timestamp regression')
                if old.get('message_id') is not None and mid <= old['message_id']:
                    raise Fail('message id must advance')
                eligible[source] = dict(entry, archive=str(archive.resolve().relative_to(root.resolve())))
            # Snapshot the validated report: retries send exactly these bytes.
            snapshot = run_dir / '.staged-report.md'
            fd, tmp = tempfile.mkstemp(dir=run_dir, prefix='.write-')
            try:
                with os.fdopen(fd, 'wb') as f: f.write(data)
                os.replace(tmp, snapshot)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
            durable(snapshot)
            digest_sha = hashlib.sha256(data).hexdigest()
            for entry in eligible.values(): durable(root / entry['archive'])
            busy = {s for p in d['pending'].values() for s in p['sources']}
            if busy & set(eligible): raise Fail('resolve older pending report first')
            # Keep even an empty batch: its report may still need recovery.
            del d['runs'][run_id]
            d['pending'][run_id] = {'report': str(snapshot.relative_to(root)), 'sha256': digest_sha, 'chat': d['chat'], 'thread': d['thread'], 'attempts': [],
                                    'cutoff': batch['cutoff'], 'sources': eligible}
            atomic(path, state)
            return {'staged': run_id, 'digest': name, 'sources': len(eligible)}
        if args.command == 'deliver':
            run_id = safe_id(args.run_id, 'run_id')
            d = digest_of(state, root, name)
            if run_id not in d['pending']: raise Fail('unknown run_id for digest ' + name + ': ' + run_id)
            batch = d['pending'][run_id]
            receipt = root / 'committed' / name / (run_id + '.json')
            if receipt.is_file():  # sent and recorded, but the crash came before the cursors moved
                saved = read_json(receipt)
                if saved.get('sha256') != batch.get('sha256') or saved.get('delivery', {}).get('exit') != 0:
                    raise Fail('delivery receipt does not match this pending report; ask the owner')
                apply(d, batch, run_id); atomic(path, state)
                return {'delivered': run_id, 'digest': name, 'chat': batch['chat'], 'recovered_from_receipt': True,
                        'sources': len(batch['sources'])}
            if batch.get('chat') != d['chat'] or batch.get('thread') != d['thread']:
                raise Fail('destination of this report is no longer the configured one; drop it and re-run the digest')
            for source, entry in batch['sources'].items():
                if d['sources'].get(source) != entry.get('expected'):
                    raise Fail('stale pending cursor')
            snap = root / batch['report']
            if batch.get('sha256') is None or not snap.is_file():
                raise Fail('staged report snapshot is missing; drop this run')
            data = snap.read_bytes()
            if hashlib.sha256(data).hexdigest() != batch['sha256']:
                raise Fail('staged report snapshot changed; drop this run')
            attempts = batch.get('attempts', [])
            unknown = sum(1 for a in attempts if 'finished' not in a)
            if len(attempts) >= MAX_ATTEMPTS and not args.owner_retry:
                raise Fail(str(len(attempts)) + ' attempts made (' + str(unknown) + ' with unknown outcome, possibly sent); '
                           'ask the owner: fix the cause and run deliver --owner-retry, or drop this run')
            # Record the attempt first: if we crash mid-send, the next run sees it and re-sends (a duplicate, never a loss).
            attempt = {'started': dt.datetime.now(dt.timezone.utc).isoformat()}
            batch.setdefault('attempts', []).append(attempt)
            atomic(path, state)
            # Re-read the owner's config right before sending: an edit applies to every send not yet started.
            if authorized_chat(root, name) != (batch['chat'], batch['thread']):
                attempt.update(exit=None, output='destination changed before send; nothing sent')
                atomic(path, state)
                raise Fail('destination of this report is no longer the configured one; drop it and re-run the digest')
            cmd = ['iva', 'post', '--md-file', '-', '--chat', batch['chat']]
            if batch['thread']: cmd += ['--thread-id', batch['thread']]
            try:  # the verified bytes go on stdin: nothing can swap the file between check and send
                p = subprocess.run(cmd, input=data, capture_output=True, timeout=POST_TIMEOUT)
                code = p.returncode
                out = (p.stdout + p.stderr).decode('utf-8', 'replace').strip()[-500:]
            except subprocess.TimeoutExpired:
                code, out = None, 'iva post timed out after ' + str(POST_TIMEOUT) + 's; delivery unknown'
            except OSError as e:
                code, out = None, 'could not run iva: ' + str(e)
            acked = code == 0 and ('Rich post sent to ' + batch['chat']) in out
            attempt.update(finished=dt.datetime.now(dt.timezone.utc).isoformat(), exit=code, output=out, acked=acked)
            if not acked:
                atomic(path, state)
                raise Fail('delivery not acknowledged, report stays pending: ' + out)
            evidence = {'via': 'iva post', 'chat': batch['chat'], 'thread': batch['thread'],
                        'report': batch['report'], 'sha256': batch['sha256'], 'exit': 0,
                        'acknowledgement': 'Rich post sent to ' + batch['chat'], 'output': out, 'at': attempt['finished']}
            history = private_dir(root / 'committed' / name)
            atomic(history / (run_id + '.json'), dict(batch, delivery=evidence))  # receipt first: see the recovery above
            apply(d, batch, run_id)
            atomic(path, state)
            return {'delivered': run_id, 'digest': name, 'chat': batch['chat'], 'sources': len(batch['sources'])}
        if args.command == 'drop':
            # Discard a pending report without advancing any cursor: its interval is read again.
            run_id = safe_id(args.run_id, 'run_id')
            if not args.reason.strip(): raise Fail('reason required')
            d = digest_of(state, root, name)
            if run_id not in d['pending']: raise Fail('unknown run_id for digest ' + name + ': ' + run_id)
            history = private_dir(root / 'committed' / name)
            atomic(history / (run_id + '.dropped.json'), dict(d['pending'][run_id], dropped=args.reason))
            del d['pending'][run_id]
            atomic(path, state)
            return {'dropped': run_id, 'digest': name}

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Fail(message)

def main():
    p = Parser()
    sub = p.add_subparsers(dest='command', required=True, parser_class=Parser)
    sh = sub.add_parser('show'); sh.add_argument('--digest')
    b = sub.add_parser('begin')
    b.add_argument('--digest', required=True); b.add_argument('--chat', required=True)
    b.add_argument('--run-id', required=True); b.add_argument('--bootstrap', required=True)
    b.add_argument('sources', nargs='+')
    s = sub.add_parser('stage'); s.add_argument('--digest', required=True); s.add_argument('batch')
    dv = sub.add_parser('deliver'); dv.add_argument('--digest', required=True); dv.add_argument('run_id')
    dv.add_argument('--owner-retry', action='store_true', help='one more attempt after the limit, only on the owner\'s word')
    dr = sub.add_parser('drop'); dr.add_argument('--digest', required=True); dr.add_argument('run_id')
    dr.add_argument('--reason', required=True)
    try:
        result = execute(p.parse_args())
    except Fail as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False))
        sys.exit(1)
    except Exception as e:  # corrupt state or unexpected input: still a JSON error
        print(json.dumps({'error': type(e).__name__ + ': ' + str(e)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()

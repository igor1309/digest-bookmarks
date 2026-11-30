# digest-bookmarks

An Iva plugin that keeps a persistent per-source cursor for recurring digests. Each digest
has a name, a cursor per source, and the one chat the owner allowed it to be delivered to. A run reads each source
from where the last delivered digest stopped instead of a fixed calendar window, saves the
finished report before delivery, and advances cursors only after delivery of that report to
that chat is confirmed. A run that was missed or crashed is picked up by the next one.

It ships one skill (`skills/digest-bookmarks/SKILL.md`) and one local script
(`scripts/bookmarks.py`) with the commands `show`, `begin`, `stage`, `commit` and `drop`. Every
command prints JSON; any error is `{"error": ...}` with a non-zero exit code. The batch format
is in [skills/digest-bookmarks/scripts/README.md](skills/digest-bookmarks/scripts/README.md).

## What it does not do

It does not fetch sources, send messages or schedule runs: the agent does those with its own
tools. The script checks mechanical invariants: the digest and chat are listed by the owner, cursors are
not stale, IDs only advance, each run is begun once and staged with the cutoff `begin` froze for it, nothing is newer than that cutoff, the report and archives
exist inside the run's private folder, and the delivery being committed names the same report
and chat as the pending run. It cannot prove that a fetch was complete, that the analysis was
right, or that the delivery evidence is real; the skill tells the agent to check delivery in
Trace before `commit`.

So it narrows, but does not remove, the ways a digest goes wrong. Messages can still be missed
if the agent marks an incomplete fetch as complete. When delivery is uncertain, the report is
delivered again, so the owner may get a duplicate.

## Requirements

- `python3` (standard library only)
- a POSIX system (`fcntl` file locks, atomic rename)

## Install

```bash
iva plugin add igor1309/digest-bookmarks
```

## Setup

The owner lists each digest and its chat in
`data/plugin-data/digest-bookmarks/digests.json` (under `$ASSISTANT_DATA_DIR` if set):

```json
{"digests": {"ai": {"chat": "tg:-1001234567"}}}
```

The script only reads this file. A digest or chat that is not listed is refused, and a
report staged for a chat the owner has since changed is never committed; `drop` discards it
without moving cursors, so the next run reads that interval again for the new chat.

## Data it keeps

Everything is under `$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks/`
(fallback `data/plugin-data/digest-bookmarks/`), created with mode 0700:

- `digests.json`: written by the owner, the allowed chat per digest.
- `bookmarks.json`: per digest, the cursors (timestamp and message id per
  source) and the pending reports.
- `runs/<digest>/<run_id>/`: the report and the archive of fetched source messages for each
  run. These hold copies of the source content.
- `committed/<digest>/<run_id>.json`: the record of each committed run with its delivery
  evidence; `<run_id>.dropped.json` for a dropped one.

Nothing is deleted automatically. To free space, delete old report and archive files under
`runs/`, but keep the run folders and `committed/` records: they mark run ids as used. Keep
any run that is still pending in `bookmarks.json`.

## Remove

```bash
iva plugin remove digest-bookmarks
rm -rf data/plugin-data/digest-bookmarks   # also drops cursors, reports and archives
```

## Upgrade from 1.0.x

1.0.x state has no digest names. It is read as the digest `default`; add `default` with its
chat to `digests.json`. A report left pending by 1.0.x cannot be committed; `drop` it.

## Test

```bash
python3 skills/digest-bookmarks/scripts/test_bookmarks.py
```

It runs only in a temporary directory.

## Keys

none

## Network

none

## License

MIT, see [LICENSE](LICENSE).

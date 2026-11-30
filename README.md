# digest-bookmarks

An Iva plugin that keeps a persistent per-source cursor for recurring digests, so each run
reads every source from where the last delivered digest stopped instead of a fixed calendar
window. A run that was missed, failed or crashed leaves the cursors where they were, and the
next run reads that interval again.

It is a ledger only. It ships one skill (`skills/digest-bookmarks/SKILL.md`) and one local
script (`skills/digest-bookmarks/scripts/bookmarks.py`) with three commands: `show`, `begin` and `commit`. The script
sends nothing, starts no other program, has no network code, reads no keys and takes no file
paths from its caller: `commit` reads its batch as JSON on stdin. Every command prints JSON;
any error is `{"error": ...}` with a non-zero exit code.

## How a run works

1. `begin` registers the sources, returns their cursors and freezes a cutoff for the run.
2. The agent fetches each source after its cursor, up to the cutoff, and writes the digest.
3. The agent delivers the digest the way the owner set up, with an Iva tool or command that
   reports that the message was sent to that destination (a dry run confirms nothing). Delivery belongs to Iva, not to this plugin. A reply that
   carries the digest is not confirmed in the same turn, so the skill never commits there.
4. Only after delivery succeeded, the agent runs `commit`. It checks the batch and moves the
   cursors to the newest message each source's digest covered.

The script checks mechanical invariants: the run is the open one for that digest and is
committed once, the cutoff is the one `begin` froze, every source in the batch was begun in that run, the expected cursors are current, IDs
only advance, timestamps do not go back or past the cutoff. A partial fetch or an empty
interval leaves its cursor. One run per digest is open at a time; a new `begin` replaces an
unfinished one.

## What it does not guarantee

- It cannot check that a digest was delivered: `commit` is the agent's statement that it
  was. If delivery fails, the agent does not commit and the interval is read again.
- Delivery is at least once. If Iva crashes after delivery but before `commit`, the next run
  covers the same messages again, so the owner can get a duplicate. Messages are never skipped
  by a crash.
- It cannot prove that a fetch was complete or that the analysis was right: messages can
  still be missed if the agent marks an incomplete fetch as complete.
- It does not fetch sources or schedule runs.

## Requirements

- `python3` (standard library only)
- a POSIX system (`fcntl` file locks, atomic rename)

## Install

```bash
iva plugin add digest-bookmarks
```

This installs the commit the Marketplace reviewed. Without the Marketplace, pin that commit:
`iva plugin add igor1309/digest-bookmarks@<full sha>`.

## Data it keeps

One file, `$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks/bookmarks.json` (fallback
`data/plugin-data/digest-bookmarks/`), plus its lock file. It holds per digest the cursor of
each source (timestamp and message id) and the open run's id and cutoff. No message content,
no reports. Folders the script creates are 0700. The folder is fixed; there is no option to
point the script elsewhere.

## Remove

```bash
iva plugin remove digest-bookmarks
```

Iva keeps the plugin's data folder after removal. To drop the cursors too, delete
`plugin-data/digest-bookmarks` inside the data folder that `iva plugin remove` names; that
path follows Iva's own configuration, so take it from there rather than from your shell.

## Upgrade from 1.x or 2.x

Cursors are kept; 1.x cursors become the digest `default`. Reports that 1.x or 2.x left
pending are forgotten: they never moved a cursor, so their intervals are read again. Files
from 2.x (`digests.json`, `runs/`, `committed/`) are no longer used; delete them to free space.
The commands `stage`, `deliver` and `drop` are gone.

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

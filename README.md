# digest-bookmarks

An Iva plugin that keeps a persistent per-source cursor for recurring digests. A digest
reads from where the last delivered digest stopped instead of a fixed calendar window,
stages the finished report durably, and advances cursors only after delivery is confirmed.
A missed or crashed run is resumed rather than skipped.

It ships one skill (`skills/digest-bookmarks/SKILL.md`) and one local script
(`scripts/bookmarks.py`) with the commands `show`, `begin`, `stage` and `commit`. Every
command prints JSON and returns a non-zero exit code on error. The batch format is in
[skills/digest-bookmarks/scripts/README.md](skills/digest-bookmarks/scripts/README.md).

## What it does not do

It does not fetch sources, send messages or schedule runs: the agent does those with its own
tools. The script checks mechanical invariants such as cursor staleness, monotonic IDs, the
frozen cutoff, and an existing archive and report. It cannot prove semantic completeness,
pagination exhaustion or real delivery; the skill tells the agent to verify delivery in
Trace before `commit`. When delivery is uncertain, the result can be a duplicate digest,
never a skipped interval.

## Requirements

- `python3` (standard library only)
- a POSIX system (`fcntl` file locks, atomic rename)

## Install

```bash
iva plugin add igor1309/digest-bookmarks
```

No setup. State lives in `$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks/`
(fallback `data/plugin-data/digest-bookmarks/`): `bookmarks.json` and `committed/<run_id>.json`.

## Remove

```bash
iva plugin remove digest-bookmarks
```

To also drop the cursors, delete `data/plugin-data/digest-bookmarks/`.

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

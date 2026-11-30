# digest-bookmarks

An Iva plugin that keeps a persistent per-source cursor for recurring digests. Each digest has
a name, a cursor per source, and one destination (a Telegram chat, optionally a forum topic)
set by the owner. A run reads each source from where the last delivered digest stopped instead
of a fixed calendar window, saves the finished report, sends it with Iva's own `iva post` to
the configured destination, and advances cursors only when that send succeeds. A run that was
missed, failed or crashed is picked up by the next one.

It ships one skill (`skills/digest-bookmarks/SKILL.md`) and one local script
(`scripts/bookmarks.py`) with the commands `show`, `begin`, `stage`, `deliver` and `drop`.
Every command prints JSON; any error is `{"error": ...}` with a non-zero exit code. The batch
format is in [skills/digest-bookmarks/scripts/README.md](skills/digest-bookmarks/scripts/README.md).

## How delivery is verified

`deliver` runs `iva post --md-file <report> --chat <chat> [--thread-id <topic>]` itself, with
the chat and topic taken from the owner's `digests.json`, never from the conversation. `iva
post` refuses any chat outside Iva's allowlist and exits non-zero when Telegram rejects the
message. Only exit 0 advances the cursors; the command line, exit code and output are kept in
`committed/<digest>/<run_id>.json`. Report content is never sent as a chat reply.

The plugin reads no key: `iva post` uses the bot token Iva already has. Its only network
traffic is that `iva post` call to api.telegram.org; the script has no network code.

## What it does not do

It does not fetch sources or schedule runs: the agent does those with its own tools. The
script checks mechanical invariants: the digest and chat are listed by the owner, each run is
begun once and staged with the cutoff `begin` froze for it, cursors are not stale, IDs only
advance, nothing is newer than that cutoff, the report and archives are inside the run's
private folder and flushed to disk before the run is recorded. It cannot prove that a fetch
was complete or that the analysis was right: messages can still be missed if the agent marks
an incomplete fetch as complete. If Iva crashes after `iva post` sent but before `deliver`
recorded it, the next run sends the report again, so the owner may get a duplicate.

## Requirements

- `python3` (standard library only)
- a POSIX system (`fcntl` file locks, atomic rename)
- Iva's `iva` command on `PATH` (it is, inside Iva)

## Install

```bash
iva plugin add digest-bookmarks
```

This installs the commit the Marketplace reviewed. Without the Marketplace, pin that commit:
`iva plugin add igor1309/digest-bookmarks@<full sha>`.

## Setup

The owner lists each digest and its destination in
`data/plugin-data/digest-bookmarks/digests.json` (under `$ASSISTANT_DATA_DIR` if set):

```json
{"digests": {"ai": {"chat": "-1001234567", "thread": 42}}}
```

`chat` is a Telegram chat id written exactly as in `TELEGRAM_ALLOWED_USER_IDS` or
`TELEGRAM_DIGEST_CHAT_ID` (otherwise `iva post` refuses it); `thread` is an optional forum
topic id. The script only reads this file. A digest or chat that is not listed is refused; a
report staged for a destination the owner has since changed is never sent, and `drop`
discards it without moving cursors, so the next run reads that interval again.

## Data it keeps

Everything is under `$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks/`
(fallback `data/plugin-data/digest-bookmarks/`). Folders the script creates are 0700 and its
files 0600; it never changes the mode of a folder that already exists.

- `digests.json`: written by the owner, the destination per digest.
- `bookmarks.json`: per digest, the cursors (timestamp and message id per source) and the
  pending reports with their delivery attempts.
- `runs/<digest>/<run_id>/`: the report and the archive of fetched source messages for each
  run. These hold copies of the source content.
- `committed/<digest>/<run_id>.json`: each delivered run with the `iva post` result;
  `<run_id>.dropped.json` for a dropped one.

Nothing is deleted automatically. To free space, delete old report and archive files under
`runs/`, but keep the run folders and `committed/` records: they mark run ids as used. Keep
any run that is still pending in `bookmarks.json`.

## Remove

```bash
iva plugin remove digest-bookmarks
rm -rf data/plugin-data/digest-bookmarks   # also drops cursors, reports and archives
```

## Upgrade from 1.x

1.0.x state has no digest names. It is read as the digest `default`; add `default` with its
destination to `digests.json`. A report left pending by an earlier version is not delivered;
`drop` it. The manual `commit` command of 1.1–1.3 is replaced by `deliver`.

## Test

```bash
python3 skills/digest-bookmarks/scripts/test_bookmarks.py
```

It runs only in a temporary directory and sends nothing: a stand-in replaces `iva`.

## Keys

none

## Network

api.telegram.org

## License

MIT, see [LICENSE](LICENSE).

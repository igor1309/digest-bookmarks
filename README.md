# digest-bookmarks

An Iva plugin that keeps a persistent per-source cursor for recurring digests. Each digest has
a name, a cursor per source, and one destination (a Telegram chat, optionally a forum topic)
set by the owner. A run reads each source from where the last delivered digest stopped instead
of a fixed calendar window, saves a private snapshot of the finished report, sends exactly that snapshot with Iva's own `iva post` to
the configured destination, and advances cursors only when that send succeeds. A run that was
missed, failed or crashed is picked up by the next one.

It ships one skill (`skills/digest-bookmarks/SKILL.md`) and one local script
(`scripts/bookmarks.py`) with the commands `show`, `begin`, `stage`, `deliver` and `drop`.
Every command prints JSON; any error is `{"error": ...}` with a non-zero exit code. The batch
format is in [skills/digest-bookmarks/scripts/README.md](skills/digest-bookmarks/scripts/README.md).

## How delivery is verified

`deliver` runs `iva post --md-file - --chat <chat> [--thread-id <topic>]` itself, with the
chat and topic taken from the owner's `digests.json`, never from the conversation. A chat must
be a numeric Telegram id or an `@username`, so it can never be read as a command-line flag.
The destination is fixed when a run begins; staging refuses if the owner changed it since, and
`deliver` re-reads `digests.json` right before each send, so an owner's edit applies to every
send not yet started. The snapshot is saved at staging with its SHA-256; `deliver` reads it,
checks the hash and passes those verified bytes to `iva post` on stdin. Iva's outbound gate
may redact secrets from them or reformat the Markdown for Telegram before sending. `iva post`
refuses any chat outside Iva's allowlist and exits non-zero when Telegram rejects the message.
Cursors advance only on exit 0 together with its acknowledgement line `Rich post sent to
<chat>`; the command, exit code, output and hash are kept in `committed/<digest>/<run_id>.json`.
Report content is never sent as a chat reply.

The receipt in `committed/` is written before the cursors move. If Iva crashes between the
two, the next `deliver` finds the receipt for the same hash and moves the cursors without
sending again. An attempt interrupted before `iva post` returned (a crash or timeout) has an
unknown outcome: the report may have been sent, and a retry may duplicate it. `deliver`
counts such attempts in its error.

A report that cannot be delivered never blocks the digest for good. After 3 attempts
`deliver` refuses until the owner decides: fix the cause and run
`deliver --owner-retry` (one more attempt), or `drop` the report, which leaves the cursors,
so the next run reads that interval again. Reports left pending by older versions are
dropped the same way.

Reports are text only. Staging refuses images (Markdown or `<img>`) and Iva `tg-widget`
blocks, which Iva would send as separate messages. So no media is fetched or uploaded for a
report; links stay plain text.

The state folder is always the owner's plugin data folder; there is no option to point the
script at another folder or another `digests.json`. The report is read once, from a regular
file (no symlink or special file) inside the run folder; those same bytes are checked, saved
and hashed.

The script reads no key itself, but what it runs does:

- `iva post` sends with Iva's Telegram bot token (`TELEGRAM_BOT_TOKEN`) and checks the chat
  against `TELEGRAM_ALLOWED_USER_IDS` and `TELEGRAM_DIGEST_CHAT_ID`.
- The script and `iva post` run in Iva's shell, which inherits every key in Iva's `.env`.
  Iva's outbound gate uses those keys to redact secrets from the text before it leaves.
- The text sent passes that gate and is recorded in Iva's Trace (`gate.outbound`), so excerpts
  of every report stay in Iva's journal as well as in this plugin's folder.

Paths in `bookmarks.json` are relative to the data folder, so pending reports survive moving it.

Its only network traffic is that `iva post` call to api.telegram.org; the script has no
network code. It always runs Iva's own `iva` from `PATH`, with no override.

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
(fallback `data/plugin-data/digest-bookmarks/`). Permissions the script enforces: folders it
creates are 0700; files it writes (`bookmarks.json`, report snapshots, `committed/` records)
are 0600. It never changes the mode of a folder that already exists, nor of files the agent
writes (`report.md`, archives); those are protected by their 0700 run folder.

- `digests.json`: written by the owner, the destination per digest.
- `bookmarks.json`: per digest, the cursors (timestamp and message id per source) and the
  pending reports with their delivery attempts.
- `runs/<digest>/<run_id>/`: the report, its staged snapshot `.staged-report.md`, and the
  archive of fetched source messages for each run. These hold copies of the source content.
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

- TELEGRAM_BOT_TOKEN
- TELEGRAM_ALLOWED_USER_IDS
- TELEGRAM_DIGEST_CHAT_ID
- (inherited) every other key in Iva's `.env` is in the environment of the script and of `iva post`; neither reads them except as above.

## Network

api.telegram.org

## License

MIT, see [LICENSE](LICENSE).

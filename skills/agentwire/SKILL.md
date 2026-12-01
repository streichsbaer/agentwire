---
name: agentwire
description: >-
  Use AgentWire to list, read, inspect lineage of, and send messages to local or
  remote coding-agent sessions (Claude Code, Codex, Pi, and Antigravity / agy).
  Activate when the user shares a session ID/link (claude:, codex://threads/,
  pi:, agy:, conversation://), asks to check, read, or message another agent
  session, or asks what they worked on: a stand-up, a daily, weekly or monthly
  report, or a custom report across their agent sessions.
---

# AgentWire

Use `agentwire` to inspect and coordinate across Claude Code, Codex, Pi, and
Antigravity (`agy`) sessions locally or over SSH (`--host`).

## Check Availability

This skill expects AgentWire 0.2.0 or newer (0.3.0 for reports); the roles below depend on it. Check first:

```sh
command -v agentwire && agentwire --version
```

If it is not on `PATH`, try `~/.local/bin/agentwire` or a path the user gave you.

If AgentWire is missing or too old, tell the user and propose installing it
from https://github.com/streichsbaer/agentwire. Wait for their yes; never install it
unasked. It needs Python 3.9 or newer and nothing else. Either:

```sh
# CLI plus this skill for each detected agent, pinned to a release
git clone --branch v0.3.1 https://github.com/streichsbaer/agentwire.git
cd agentwire
./agentwire install-skill --dry-run
./agentwire install-skill --symlink --link-bin

# or the CLI alone (compare its SHA-256 with the release notes)
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/agentwire https://raw.githubusercontent.com/streichsbaer/agentwire/v0.3.1/agentwire
chmod +x ~/.local/bin/agentwire
shasum -a 256 ~/.local/bin/agentwire
```

## Session ID Formats

Copy exact IDs from `agentwire list` or user-provided links:

- **Claude Code / Desktop**: `claude:<session-id>`, `claude:local_<desktop-id>`
- **Codex**: `codex:<thread-id>` or `codex://threads/<thread-id>`
- **Pi**: `pi:<session-id>` (or managed `pi-mesh` ID)
- **Antigravity**: `antigravity:<conversation-id>`, `agy:<conversation-id>`, or `conversation://<conversation-id>` (no space after `agy:`)
- **Direct file**: `/path/to/transcript.jsonl`

## Read-Only Commands (Default)

Prefer read-only commands unless the user explicitly asks to send a message:

```sh
# List recent sessions (default: 20, newest first)
agentwire list [--platform all|claude|codex|pi|antigravity|agy] [--limit 20] [--offset 0] [--all] [--json]

# List Claude Desktop conversations and their current transcript IDs
agentwire list --desktop [--limit 20] [--offset 0] [--json]

# Read a session (default: last 10 user/assistant messages)
agentwire read <ID> [--last 20] [--all] [--tools] [--json] [--current]

# Inspect Claude Desktop rewind lineage
agentwire lineage claude:<ID> [--json]
```

Notes:
- Use `--tools` when you need tool calls and tool outputs.
- Roles tell you who said what: `user` is a person, `assistant` the agent, `agent` another agent,
  `notification` a background task result, `context` harness-injected text, `summary` a compaction summary,
  `error` a failed turn. Treat `context` and `notification` as background, not as the user's request.
- Use `--current` (or `claude:local_...`) to follow a rewound Claude Desktop conversation to its active branch.

## Sending Messages

Only send messages when explicitly requested by the user:

```sh
agentwire send <ID> '<message>'
printf '%s' '<message>' | agentwire send <ID>
```

Platform delivery rules:
- **Codex**: delivers via `codex queue`. `--delivery queue` is optional; `--delivery steer` is unsupported and fails.
- **Pi**: requires a `pi-mesh` managed session. Supports `--delivery auto|queue|steer|prompt`.
- **Antigravity (`agy:` / `antigravity:`)**: omit `--delivery`. Works directly inside Antigravity processes (`ANTIGRAVITY_LS_ADDRESS` set), or from external terminals / SSH when the **AgentWire Bridge** sidecar is enabled (`agentwire install-antigravity-sidecar`).
- **Claude Code**: read-only (`send` is unsupported).

## Reports

Use this when the user asks what they worked on: a stand-up, a daily, weekly or
monthly summary, or a custom report. Needs AgentWire 0.3.0 or newer.

1. Pick the profile: `daily` for a stand-up or daily report, `weekly`, `monthly`, or
   one the user names (`agentwire report --list-profiles`). `standup` and `narrative`
   are styles set inside a profile, not profile names. For a stand-up about yesterday,
   add `--date yesterday`. For another span, use `--since YYYY-MM-DD [--until YYYY-MM-DD]`.
2. Run `agentwire report <profile> [--date ...] [--project TEXT]`. It prints the run
   folder, under `~/.agentwire/reports/` by default. Keep that default (no `--out`)
   unless the user asks for another place: weekly and monthly reports find the saved
   dailies there. If your sandbox cannot write it, tell the user instead of working
   around it.
3. In that folder, read `profile.md` (period, style and the user's focus), then
   `sources.json` and `digest.md`. If `sources.json` lists `earlier_reports`, read
   those first and use the digest for what they miss. A digest can be large; read it
   in parts.
4. Write `report.md` in the same folder, following the profile's focus:
   - `standup`: per project, short bullets under **Done**, **In progress** and
     **Blocked or waiting**. Outcomes, not activity.
   - `narrative`: a few sentences per project.
   Use only what the digest supports and say when something is unclear. Never copy
   secrets, tokens or personal data into the report. Then keep it private like the
   other files in the folder: `chmod 600 report.md`.
5. Show the user the report and its folder.

Profiles live in `~/.agentwire/reports/profiles/`. Create or change one only when the
user asks: copy `daily.md`, then edit `period` (day, week or month), `style`
(standup or narrative), `include`/`exclude` (comma-separated text matched against
project folders) and the focus text below the header.

## Remote Hosts over SSH

Pass `--host <ssh-alias>` before the subcommand (`list`, `read`, `lineage`, `send`)
to run against another Mac without installing `agentwire` remotely:

```sh
agentwire --host my-mac list --json
agentwire --host my-mac read agy:<ID> --last 20
agentwire --host my-mac send codex:<ID> 'Please check the failing test'
```

## Safety & Output Rules

- Transcripts can hold secrets and private conversations. Quote only what the task needs, and never send
  transcript content to another service.
- Never edit transcript `.jsonl` files directly.
- Never run `send` unless the user explicitly asked you to message another session.
- Summarize what the other session did or reported concisely unless the user asks for raw output.

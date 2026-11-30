---
name: agentwire
description: >-
  Use AgentWire to list, read, inspect lineage of, and send messages to local or
  remote coding-agent sessions (Claude Code, Codex, Pi, and Antigravity / agy).
  Activate when the user shares a session ID/link (claude:, codex://threads/,
  pi:, agy:, conversation://) or asks to check, read, or message another agent
  session.
---

# AgentWire

Use `agentwire` to inspect and coordinate across Claude Code, Codex, Pi, and
Antigravity (`agy`) sessions locally or over SSH (`--host`).

## Check Availability

Check whether `agentwire` is on `PATH` before invoking it:

```sh
command -v agentwire
```

If it is not on `PATH`, check `~/.local/bin/agentwire` or use the explicit path to
the `agentwire` script provided by the user. (Users can install the binary link
with `agentwire install-skill --link-bin`.)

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

## Remote Hosts over SSH

Pass `--host <ssh-alias>` before the subcommand (`list`, `read`, `lineage`, `send`)
to run against another Mac without installing `agentwire` remotely:

```sh
agentwire --host my-mac list --json
agentwire --host my-mac read agy:<ID> --last 20
agentwire --host my-mac send codex:<ID> 'Please check the failing test'
```

## Safety & Output Rules

- Never edit transcript `.jsonl` files directly.
- Never run `send` unless the user explicitly asked you to message another session.
- Summarize what the other session did or reported concisely unless the user asks for raw output.

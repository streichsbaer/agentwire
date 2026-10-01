# AgentWire

A single Python 3 CLI for reading local Claude Code, Codex, and Pi JSONL sessions. It can run the same code over SSH without installing AgentWire on the remote Mac.

```sh
chmod +x agentwire
./agentwire list
./agentwire read codex:SESSION_ID
./agentwire read codex://threads/SESSION_ID
./agentwire read /path/to/session.jsonl --last 20 --tools --json
./agentwire --host my-mac list --platform pi
./agentwire --host my-mac read pi:SESSION_ID --json
```

Use an SSH alias from `~/.ssh/config` for `--host`. The remote Mac needs Python 3 and access to its session files; AgentWire streams itself to `python3 -` through SSH. Session IDs are exact. A path or a `platform:ID` copied from `list` works for `read` and `send`. `read` shows the last 10 conversation messages by default; `--all` shows the whole session. `list --all` includes Claude subagents. JSON output is available for `list` and `read`.

Messages can be sent to Codex through `codex queue` and to managed Pi sessions through `pi-mesh send`:

```sh
./agentwire send codex:SESSION_ID 'Please check the failing test'
./agentwire send codex:SESSION_ID 'Please check this afterward' --delivery queue
./agentwire send pi:MANAGED_SESSION_ID 'Check this now' --delivery steer
./agentwire send pi:MANAGED_SESSION_ID 'Check this afterward' --delivery queue
printf '%s' 'Please summarize your work' | ./agentwire --host my-mac send pi:MANAGED_SESSION_ID
```

The corresponding CLI must be installed where the session runs. Codex sends use `codex queue`; its CLI does not expose steering, so `--delivery steer` fails for Codex. Pi sends require a pi-mesh managed session; `--delivery queue` maps to pi-mesh `follow-up`, while `steer` guides active work. Pi's default `auto` follows up during active work. An unmanaged Pi transcript is read-only. Claude Code transcripts are read-only because a safe CLI command for delivering into an already running Claude session has not been verified. AgentWire never edits a transcript directly.

Run the small format and SSH transport check with `python3 -m unittest -q test_agentwire.py`.

## Recent sessions and pagination

Both `list` and `list --desktop` return at most 20 items by default, newest first. Use `--limit` to change the page size and `--offset` to skip items:

```sh
./agentwire --host my-mac list --desktop --limit 20 --offset 0
./agentwire --host my-mac list --desktop --limit 20 --offset 20
./agentwire list --platform codex --limit 10 --offset 10 --json
```

Desktop conversations sort by `lastActivityAt`, falling back to the metadata file's modification time when activity is missing or invalid. Text output shows the activity timestamp in UTC; fallback timestamps are marked `(metadata mtime)`. Desktop JSON includes `updated` (epoch seconds), `updated_at` (UTC ISO timestamp), and `updated_source` (`lastActivityAt` or `metadata_mtime`). Ordinary transcript lists sort by file modification time and display that time in UTC. Ties use stable ID/path ordering.

Offsets apply after filtering and deduplication. Text output includes a next-offset hint when more results exist; JSON retains its array format without a footer. `--limit` must be positive and `--offset` non-negative. Each page is a fresh discovery, so activity between calls can move items between pages. Pagination bounds returned output; discovery still scans the files needed to establish ordering.

## Claude Desktop discovery and rewinds

A Desktop conversation can have multiple Claude transcript IDs after rewinds. AgentWire discovers the conversation metadata on the machine where Claude runs, so you can find the stable Desktop ID, title, current transcript ID, and earlier branches:

```sh
./agentwire list --desktop
./agentwire --host my-mac list --desktop --json
./agentwire --host my-mac lineage claude:OLD_TRANSCRIPT_ID --json
./agentwire --host my-mac read claude:OLD_TRANSCRIPT_ID --current --last 20 --json
./agentwire --host my-mac read claude:local_DESKTOP_CONVERSATION_ID --last 20 --json
```

`list --desktop` lists Claude Desktop conversations, including archived ones. Its IDs work in `lineage` and `read`; a `local_…` Desktop ID always resolves to that conversation's current transcript. Ordinary `list` continues to list transcript files across all supported agents. `--platform claude` can be used with either listing mode.

`read claude:TRANSCRIPT_ID` still reads that exact transcript. Add `--current` to resolve any associated old transcript ID (or JSONL path) to the transcript selected by Desktop's `cliSessionId`. This is the branch selected by the app, rather than whichever file has the newest modification time. JSON output includes `session.requested`, the resolved `session.id`, `session.conversation_id`, and `session.lineage` with the metadata path, evidence source, known transcript IDs, and rewind edges. Text output also identifies the conversation and original request.

`lineage` reports all recorded rewind edges, including sibling branches, and the current transcript ID. An old ID associated with multiple Desktop conversations is ambiguous: AgentWire reports the matching Desktop IDs so you can choose one. Missing metadata or a missing current transcript produces an error rather than guessing. Lineage inspection still works when a transcript has been removed.

Claude transcript reads follow message `uuid`/`parentUuid` links to the most recent main conversation leaf, excluding discarded branches, sidechains, and internal metadata messages. Explicitly selected subagent transcripts remain readable: files without main conversation messages use their subagent branch. Progress, system, and internal metadata records can link conversation messages. Compaction boundaries stop traversal; `logicalParentUuid` is not followed. Legacy transcripts without UUIDs retain file-order reading. `--all` shows the whole selected conversation branch, not an archive of discarded branches. AgentWire does not concatenate ancestral Claude transcripts because their copied history would duplicate messages and restore discarded turns.

Discovery reads these locations on the target machine:

| Source | Default location | Override |
| --- | --- | --- |
| Claude transcripts | `~/.claude/projects/**/*.jsonl` | `CLAUDE_CONFIG_DIR` sets the parent of `projects/` |
| Claude Desktop metadata | `~/Library/Application Support/Claude/claude-code-sessions/**/*.json` | `CLAUDE_DESKTOP_SESSIONS_DIR` sets the metadata root |

Desktop metadata fields (`sessionId`, `cliSessionId`, `priorCliSessionIds`, `rewindEdges`) are observed app internals, not a guaranteed public API. AgentWire reads only identity and lineage fields into its output; embedded prompts and tool configuration are not exposed or executed. Malformed or partially written metadata files are skipped. With `--host`, discovery and resolution happen remotely; environment overrides must be set on that host.

`--current` and `lineage` currently support Claude Desktop only. CLI-only Claude sessions remain readable by exact ID without Desktop metadata. Codex retains its existing same-ID rollout handling, and Pi retains its existing message-branch handling; AgentWire does not infer cross-session lineage for either platform.

The transcript branch reader follows the approach in Anthropic's [SDK session implementation](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/sessions.py). See also the official [session documentation](https://code.claude.com/docs/en/agent-sdk/sessions) for independent fork behavior.

# AgentWire

Let your coding agents read each other's sessions and send each other messages, across Claude Code, Codex, Pi and Antigravity, on this Mac or on another one over SSH.

AgentWire is one Python file with no dependencies. An agent (or you) can list recent sessions, read what another agent was asked and what it answered, follow Claude Desktop rewinds to the current branch, queue a message into a running Codex, Pi or Antigravity session, and collect a day's, week's or month's work into a report for your stand-up. A bundled agent skill teaches Claude Code, Codex and Antigravity to do this on their own when you paste a session link.

| Agent | List and read | Send |
| --- | --- | --- |
| Claude Code (CLI and Desktop) | Yes, including Desktop conversations, rewinds and subagents | No, read-only |
| Codex | Yes, including subagents and inter-agent messages | Yes, queued with `codex queue` |
| Pi | Yes | Yes, for sessions managed by [pi-mesh](https://github.com/streichsbaer/pi-mesh) |
| Antigravity | Yes | Yes, with `agentapi` or the AgentWire Bridge sidecar |

Requirements: Python 3.9 or newer, standard library only. AgentWire is developed on macOS; the tests also run on Linux in CI. `--host` needs SSH access and `python3` on the other machine, and nothing else is installed there.

Session formats are observed app internals, not public APIs, so a harness release can change them. Transcripts often hold secrets and private conversations: AgentWire reads them only on the machine where they live (or through your own SSH connection), sends them nowhere else, and never edits them.

## Install

Clone the repository, then optionally install the agent skill and put `agentwire` on your `PATH`:

```sh
git clone --branch v0.3.1 https://github.com/streichsbaer/agentwire.git
cd agentwire
./agentwire install-skill --dry-run
./agentwire install-skill --symlink --link-bin
```

For the CLI alone, download the single file from a release tag and compare its SHA-256 with the one in the [release notes](https://github.com/streichsbaer/agentwire/releases):

```sh
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/agentwire https://raw.githubusercontent.com/streichsbaer/agentwire/v0.3.1/agentwire
shasum -a 256 ~/.local/bin/agentwire
chmod +x ~/.local/bin/agentwire
agentwire --version
```

## Usage

```sh
agentwire list
agentwire list --platform agy
agentwire read codex:SESSION_ID
agentwire read codex://threads/SESSION_ID
agentwire read antigravity:SESSION_ID
agentwire read agy:SESSION_ID
agentwire read conversation://SESSION_ID
agentwire read /path/to/session.jsonl --last 20 --tools --json
agentwire --host my-mac list --platform pi
agentwire --host my-mac read pi:SESSION_ID --json
agentwire report daily --date yesterday
```

Without `--link-bin`, run `./agentwire` from the checkout instead. Use an SSH alias from `~/.ssh/config` for `--host`. The remote Mac needs Python 3 and access to its session files; AgentWire streams itself to `python3 -` through SSH. Session IDs are exact. A path or a `platform:ID` copied from `list` works for `read` and `send` (`agy:` is a shorthand alias for `antigravity:`). `read` shows the last 10 conversation messages by default; `--all` shows the whole session. `list --all` includes Claude and Codex subagents. JSON output is available for `list`, `read` and `lineage`.

Messages can be sent to Codex through `codex queue`, to managed Pi sessions through `pi-mesh send`, and to Antigravity sessions through `agentapi send-message` (or the optional `AgentWire Bridge` sidecar):

```sh
agentwire send codex:SESSION_ID 'Please check the failing test'
agentwire send codex:SESSION_ID 'Please check this afterward' --delivery queue
agentwire send pi:MANAGED_SESSION_ID 'Check this now' --delivery steer
agentwire send pi:MANAGED_SESSION_ID 'Check this afterward' --delivery queue
printf '%s' 'Please summarize your work' | agentwire --host my-mac send pi:MANAGED_SESSION_ID
agentwire send agy:SESSION_ID 'Please check this next'
```

The corresponding CLI must be installed where the session runs. Codex sends use `codex queue`; its CLI does not expose steering, so `--delivery steer` fails for Codex. Pi sends require a pi-mesh managed session; `--delivery queue` maps to pi-mesh `follow-up`, while `steer` guides active work. Pi's default `auto` follows up during active work. An unmanaged Pi transcript is read-only. Claude Code transcripts are read-only because a safe CLI command for delivering into an already running Claude session has not been verified. AgentWire never edits a transcript directly.

`send` looks for `codex` and `pi-mesh` on `PATH`, then in `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`, because a non-interactive SSH shell often has only `/usr/bin:/bin` on its `PATH`. Set `AGENTWIRE_CODEX` or `AGENTWIRE_PI_MESH` to an executable's path to choose one explicitly, or `AGENTWIRE_TOOL_DIRS` (a `:`-separated list) to replace the fallback folders. With `--host`, set these on the remote machine.

## Reports

`agentwire report` collects every session that was active in a period, across all four agents on this machine, so an agent can write a stand-up note or a weekly or monthly summary from it:

```sh
agentwire report daily --date yesterday
agentwire report weekly
agentwire report monthly --date 2026-11-01
agentwire report daily --since 2026-11-24 --until 2026-11-28 --project api
agentwire report --list-profiles
```

Each run writes a folder such as `~/.agentwire/reports/2026-11-30_daily/` (set `AGENTWIRE_REPORTS_DIR` or `--out` to change it):

| File | Contents |
| --- | --- |
| `digest.md` | Per project and session, your requests in the window with the agent's final reply to each, shortened |
| `sources.json` | Every session included (platform, ID, path, project, first and last activity, message counts), the window, filters, limits, and earlier reports inside the window |
| `profile.md` | A copy of the profile used for this run |
| `report.md` | Written by the agent, not by AgentWire; the skill has the agent set it to mode 600 |

Windows follow your local time zone: `day` is a calendar day, `week` runs Monday to Sunday, `month` is a calendar month, all ending now at the latest. Only messages timestamped inside the window count, so a long-running session contributes just that period's work. Harness-injected context, notifications, subagents and Codex inter-agent messages whose content is stored encrypted are left out. Projects come from each session's working folder; for Antigravity, AgentWire reads the workspace and title from Antigravity's `conversation_summaries.db` (read-only). Claude history from before a compaction is included, and messages copied into a newer transcript by a rewind or fork count once. Each session shows its first turn and its latest ones, up to 20 turns for a day, 12 for a week and 8 for a month (`--max-turns` changes this).

Profiles live in `~/.agentwire/reports/profiles/`. `daily`, `weekly` and `monthly` are created on first use; add your own by copying one:

```markdown
---
period: week
style: narrative
include: api, billing
exclude: scratch
---
What shipped for the customer this week, decisions they need to know about, and open questions.
```

`style` is `standup` (done, in progress, blocked) or `narrative`. `include` and `exclude` match text in project folders. The text below the header tells the agent what you care about. The bundled skill tells agents how to turn the digest into `report.md`. Report folders are private to your user (mode 700), and `report` runs only on the machine whose sessions it reads.

## Who said what

A transcript's recorded `user` role means "input to the model", which includes text the harness injects. `read` labels each message by who most likely wrote it. Structured fields decide where the transcript has them (Claude's `origin.kind`, Codex `agent_message`); otherwise the label is a heuristic:

| Role | Meaning |
| --- | --- |
| `user` | Something a person typed, including Claude messages queued while the agent was working |
| `assistant` | The agent's reply |
| `agent` | A message from another agent: Claude peer messages, or Codex `agent_message` items (`name` shows sender, or sender -> recipient) |
| `notification` | Background task results and other app-routed events |
| `context` | Harness-injected text, such as `<system-reminder>`, `<environment_context>` or AGENTS.md instructions |
| `summary` | A Claude compaction summary standing in for earlier history |
| `error` | A turn that failed or was aborted (Antigravity, Pi) |
| `tool_call`, `tool_result` | Tool traffic, shown with `--tools` |

Injected text is recognised only as complete envelopes with known tags at the start of a message, so a person quoting a tag mid-message keeps their text, but a pasted complete envelope will be labelled `context`. JSON adds `recorded_role` when the label differs from what the transcript recorded. `--last N` counts only `user`, `assistant` and `agent` turns. Antigravity retries rewrite earlier steps; AgentWire keeps the retried attempt and drops the failed one.

## Agent skill

A canonical `SKILL.md` for Claude Code, Codex, and Antigravity is bundled at [skills/agentwire/SKILL.md](skills/agentwire/SKILL.md). Install it for all detected agents on this machine (checking both existing config folders and binaries on `PATH`):

```sh
./agentwire install-skill --dry-run
./agentwire install-skill --symlink --link-bin
```

- Auto-detection checks Claude Code (`~/.claude` / `claude`), Codex (`~/.codex` / `codex`), Antigravity (`~/.gemini/config` / `~/.gemini/antigravity` / `agentapi` / `agy`), and `~/.agents`.
- Use `--symlink` to link each agent's skill directory back to `skills/agentwire` (central single source of truth), or omit it to copy `SKILL.md`. Prefer `--symlink`: Codex reads `~/.agents/skills` as well as its own folder, and two separate copies can make it list the skill twice.
- Use `--link-bin` to symlink `agentwire` into `~/.local/bin/agentwire` (or `$AGENTWIRE_BIN_DIR`) so every agent can call `agentwire` directly on `PATH`. If that folder is not on your `PATH`, `install-skill` says so and prints the line to add to your shell profile; it never edits shell files.
- `--dry-run` shows what would change. A `conflict` usually means an older copy of the skill; rerun with `--force` to replace it.
- Use `--agent <claude,codex,antigravity,agents>` or `--all-agents` to override detection, `--scope project` to install into the enclosing Git repository (or the current folder outside one, never your home folder) instead of your home directory, and `--force` to overwrite modified files or existing links.
- `--force` never deletes a directory with other content: a skill folder holding anything besides `SKILL.md`, or a directory where the `agentwire` link would go, is left alone with an error. Targets that resolve to the bundled skill source are refused.

## Antigravity sessions and bridge

Antigravity transcripts are discovered under `~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript_full.jsonl` (falling back to `transcript.jsonl`), as well as `~/.gemini/antigravity-cli/brain/...` and `~/.gemini/antigravity-ide/brain/...`. Set `ANTIGRAVITY_HOME` to override the Antigravity root (which looks under `$ANTIGRAVITY_HOME/brain/` and `$ANTIGRAVITY_HOME/bin/agentapi`). `agy` is accepted anywhere `antigravity` is accepted (`--platform agy`, `agy:ID`), alongside `conversation://ID` links.

`agentapi` only runs directly when `ANTIGRAVITY_LS_ADDRESS` is set in the environment (for example, inside an Antigravity agent session or sidecar). To send from an external terminal or over `--host` SSH:

```sh
agentwire install-antigravity-sidecar
```

This writes `~/.gemini/config/sidecars/agentwire-bridge/sidecar.json` without modifying `config.json`. Enable **AgentWire Bridge** in Antigravity's Automations / Sidecars settings; it runs `agentwire antigravity-bridge` with `ANTIGRAVITY_LS_ADDRESS` and listens on `~/.gemini/antigravity/agentwire-bridge.sock` (`AGENTWIRE_ANTIGRAVITY_BRIDGE_SOCKET` overrides the socket path). Antigravity `send` rejects `--delivery` because `agentapi` does not expose delivery modes. The bridge takes a lock next to its socket, refuses to start when another bridge is answering or the path is not a socket, replaces only a stale socket, and on exit removes only the socket it created.

## Recent sessions and pagination

Both `list` and `list --desktop` return at most 20 items by default, newest first. Use `--limit` to change the page size and `--offset` to skip items:

```sh
agentwire --host my-mac list --desktop --limit 20 --offset 0
agentwire --host my-mac list --desktop --limit 20 --offset 20
agentwire list --platform codex --limit 10 --offset 10 --json
```

Desktop conversations sort by `lastActivityAt`, falling back to the metadata file's modification time when activity is missing or invalid. Text output shows the activity timestamp in UTC; fallback timestamps are marked `(metadata mtime)`. Desktop JSON includes `updated` (epoch seconds), `updated_at` (UTC ISO timestamp), and `updated_source` (`lastActivityAt` or `metadata_mtime`). Ordinary transcript lists sort by file modification time and display that time in UTC. Ties use stable ID/path ordering.

Offsets apply after filtering and deduplication. Text output includes a next-offset hint when more results exist; JSON retains its array format without a footer. `--limit` must be positive and `--offset` non-negative. Each page is a fresh discovery, so activity between calls can move items between pages. Pagination bounds returned output; discovery still scans the files needed to establish ordering.

## Claude Desktop discovery and rewinds

A Desktop conversation can have multiple Claude transcript IDs after rewinds. AgentWire discovers the conversation metadata on the machine where Claude runs, so you can find the stable Desktop ID, title, current transcript ID, and earlier branches:

```sh
agentwire list --desktop
agentwire --host my-mac list --desktop --json
agentwire --host my-mac lineage claude:OLD_TRANSCRIPT_ID --json
agentwire --host my-mac read claude:OLD_TRANSCRIPT_ID --current --last 20 --json
agentwire --host my-mac read claude:local_DESKTOP_CONVERSATION_ID --last 20 --json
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

## Tests

Run `python3 -m unittest -q test_agentwire.py`. The tests build small fixture transcripts under a temporary home folder.

## Licence

MIT. See [LICENSE](LICENSE). Session formats are observed, not public APIs, and can change with any harness release.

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

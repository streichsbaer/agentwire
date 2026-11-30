import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(__file__).with_name("agentwire")


class ClaudeLineageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.project = self.home / ".claude/projects/p"
        self.metadata = self.home / "Library/Application Support/Claude/claude-code-sessions/account/project"
        self.env = dict(os.environ, HOME=str(self.home),
                        CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
                        CLAUDE_DESKTOP_SESSIONS_DIR=str(self.metadata.parent.parent))
        fake_bin = self.home / "bin"
        fake_bin.mkdir()
        ssh = fake_bin / "ssh"
        ssh.write_text("#!/bin/sh\nexec python3 -\n")
        ssh.chmod(0o755)
        self.env["PATH"] = str(fake_bin) + os.pathsep + self.env["PATH"]

    def transcript(self, ident, records):
        self.project.mkdir(parents=True, exist_ok=True)
        path = self.project / (ident + ".jsonl")
        path.write_text("".join(json.dumps(row) + "\n" for row in records))
        return path

    def message(self, ident, parent, text, role="assistant", **kwargs):
        return dict(type=role, uuid=ident, parentUuid=parent,
                    message={"content": text}, **kwargs)

    def desktop(self, ident="local_task", current="current", **kwargs):
        self.metadata.mkdir(parents=True, exist_ok=True)
        record = dict(sessionId=ident, cliSessionId=current, cwd="/project", title="Writer",
                      priorCliSessionIds=["old", "middle"], rewindEdges=[
                          {"parent": "old", "child": "middle", "forkPoint": "root"},
                          {"parent": "middle", "child": current, "forkPoint": "root"}],
                      promptAppendSnapshot={"append": "UNTRUSTED INSTRUCTIONS"})
        record.update(kwargs)
        path = self.metadata / (ident + ".json")
        path.write_text(json.dumps(record))
        return path

    def command(self, *args, error=None):
        result = subprocess.run([sys.executable, str(CLI), *args], env=self.env,
                                text=True, capture_output=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_discovery_current_exact_and_remote_lineage(self):
        root = self.message("root", None, "shared", role="user")
        old = self.transcript("old", [root, self.message("discarded", "root", "old answer")])
        self.transcript("middle", [root, self.message("intermediate", "root", "middle answer")])
        self.transcript("current", [root, self.message("latest", "root", "current answer")])
        self.desktop()
        # An ancestor can be touched later without becoming the selected branch.
        os.utime(old, (old.stat().st_mtime + 100, old.stat().st_mtime + 100))
        discovered = self.command("list", "--desktop", "--json")
        self.assertEqual(discovered[0]["id"], "local_task")
        self.assertEqual(discovered[0]["current_id"], "current")
        self.assertNotIn("UNTRUSTED", json.dumps(discovered))
        self.assertEqual(self.command("read", "claude:old", "--json")["messages"][-1]["text"], "old answer")
        for target in ("claude:old", "claude:middle", "claude:current", "claude:local_task", str(old)):
            read = self.command("read", target, "--current", "--all", "--json")
            self.assertEqual(read["session"]["id"], "current")
            self.assertEqual(read["session"]["requested"], target)
            self.assertEqual([m["text"] for m in read["messages"]], ["shared", "current answer"])
        self.assertEqual(self.command("read", "claude:local_task", "--json")["session"]["id"], "current")
        lineage = self.command("--host", "test", "lineage", "claude:old", "--json")
        self.assertEqual(lineage["transcript_ids"], ["old", "middle", "current"])
        self.assertEqual(len(lineage["rewind_edges"]), 2)
        self.assertEqual(self.command("--host", "test", "read", "claude:old", "--current", "--json")["session"]["id"], "current")
        self.assertEqual(self.command("--host", "test", "list", "--desktop", "--json"), discovered)

    def test_missing_ambiguous_and_malformed_metadata(self):
        self.transcript("old", [self.message("root", None, "old")])
        self.command("read", "claude:old", "--current", "--json", error="unknown")
        self.desktop(current="missing")
        self.command("read", "claude:old", "--current", "--json", error="No session found")
        self.desktop("local_other", current="other")
        self.command("lineage", "claude:old", "--json", error="Ambiguous Desktop")
        self.assertEqual(self.command("lineage", "claude:local_other", "--json")["current_id"], "other")
        (self.metadata / "broken.json").write_text('{"sessionId":')
        (self.metadata / "wrong-shape.json").write_text('[]')
        self.assertEqual(len(self.command("list", "--desktop", "--json")), 2)
        self.command("read", "codex:old", "--current", "--json", error="Claude only")

    def test_message_branches_progress_tools_and_compaction(self):
        root = self.message("root", None, "question", role="user")
        current = self.message("current", "root", "selected")
        path = self.transcript("branches", [root,
            self.message("discarded", "root", "discarded"), current,
            self.message("side", "root", "subagent", isSidechain=True),
            {"type": "progress", "uuid": "progress", "parentUuid": "current"},
            {"type": "user", "uuid": "tool", "parentUuid": "progress", "message": {"content": [
                {"type": "tool_result", "content": "tool output"}]}},
            self.message("answer", "tool", "finished")])
        (path).write_text(path.read_text() + '{"partial":')
        read = self.command("read", str(path), "--tools", "--all", "--json")
        self.assertEqual([m["text"] for m in read["messages"]], ["question", "selected", "tool output", "finished"])
        self.transcript("compact", [root, current,
            {"type": "system", "uuid": "boundary", "parentUuid": None, "logicalParentUuid": "current"},
            self.message("summary", "boundary", "summary", role="user", isCompactSummary=True),
            self.message("after", "summary", "after compaction")])
        self.assertEqual([m["text"] for m in self.command("read", "claude:compact", "--all", "--json")["messages"]],
                         ["summary", "after compaction"])

    def test_sibling_forks_missing_ancestor_and_invalid_links(self):
        self.transcript("current", [self.message("root", None, "selected branch")])
        self.transcript("sibling", [self.message("root", None, "newer experiment")])
        self.desktop(priorCliSessionIds=["old", "sibling"], rewindEdges=[
            {"parent": "old", "child": "sibling", "forkPoint": "fork"},
            {"parent": "old", "child": "current", "forkPoint": "fork"}])
        # No old file exists: metadata is sufficient to resolve its conversation.
        self.assertEqual(self.command("read", "claude:old", "--current", "--json")["messages"][-1]["text"], "selected branch")
        self.assertEqual(len(self.command("lineage", "claude:sibling", "--json")["rewind_edges"]), 2)
        self.transcript("cycle", [self.message("a", "b", "a"), self.message("b", "a", "b")])
        self.command("read", "claude:cycle", "--json", error="No main conversation leaf")
        self.transcript("invalid", [self.message("a", {}, "a")])
        self.command("read", "claude:invalid", "--json", error="Invalid Claude transcript parentUuid")

    def test_activity_order_and_pagination(self):
        for index in range(25):
            metadata = self.desktop("local_%02d" % index, current="transcript_%02d" % index,
                                    lastActivityAt=1700000000000 + index * 1000)
            # Reverse filesystem recency to prove activity drives Desktop ordering.
            os.utime(metadata, (1700000100 - index, 1700000100 - index))
        first = self.command("list", "--desktop", "--json")
        self.assertEqual(len(first), 20)
        self.assertEqual(first[0]["id"], "local_24")
        self.assertEqual(first[0]["updated"], 1700000024)
        self.assertEqual(first[0]["updated_at"], "2023-11-14T22:13:44Z")
        self.assertEqual(first[0]["updated_source"], "lastActivityAt")
        second = self.command("--host", "test", "list", "--desktop", "--offset", "20", "--json")
        self.assertEqual([item["id"] for item in second], ["local_%02d" % i for i in range(4, -1, -1)])
        self.assertEqual(self.command("list", "--desktop", "--offset", "25", "--json"), [])
        result = subprocess.run([sys.executable, str(CLI), "list", "--desktop", "--limit", "2"],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2023-11-14T22:13:44Z", result.stdout)
        self.assertIn("More results: use --offset 2 --limit 2", result.stdout)
        self.command("list", "--offset", "-1", "--json", error="--offset must be non-negative")
        self.command("--host", "test", "list", "--limit", "0", "--json", error="--limit must be positive")

    def test_trailing_internal_message_and_explicit_subagent_read(self):
        for excluded in ({"isMeta": True}, {"isSidechain": True}, {"teamName": "reviewers"}):
            self.transcript("meta-tail", [self.message("u", None, "question", role="user"),
                self.message("a", "u", "answer"),
                self.message("meta", "a", "internal", role="user", **excluded)])
            self.assertEqual([m["text"] for m in self.command("read", "claude:meta-tail", "--json")["messages"]],
                             ["question", "answer"])
        path = self.transcript("subagent", [self.message("u", None, "task", role="user", isSidechain=True),
            self.message("a", "u", "subagent answer", isSidechain=True),
            self.message("meta", "a", "internal", role="user", isSidechain=True, isMeta=True)])
        folder = self.project / "subagents"
        folder.mkdir()
        path = path.rename(folder / path.name)
        self.assertNotIn("subagent", [item["id"] for item in self.command("list", "--json")])
        self.assertIn("subagent", [item["id"] for item in self.command("list", "--all", "--json")])
        self.assertEqual([m["text"] for m in self.command("read", str(path), "--json")["messages"]],
                         ["task", "subagent answer"])

    def test_activity_fallback_and_stable_ties(self):
        for index, value in enumerate([None, "invalid", True, -1, float("nan"), float("inf"), 10**400]):
            path = self.desktop("local_%d" % index, lastActivityAt=value)
            os.utime(path, (1700000000, 1700000000))
        discovered = self.command("list", "--desktop", "--json")
        self.assertEqual([item["id"] for item in discovered], ["local_%d" % i for i in range(7)])
        self.assertTrue(all(item["updated_source"] == "metadata_mtime" for item in discovered))
        self.assertTrue(all(item["updated"] == 1700000000 for item in discovered))
        result = subprocess.run([sys.executable, str(CLI), "list", "--desktop", "--limit", "1"],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2023-11-14T22:13:20Z (metadata mtime)", result.stdout)
        # Ordinary pagination counts unique sessions, not duplicate Codex rollouts.
        for ident in ("a", "a", "b", "c"):
            folder = self.home / ".codex/sessions" / str(len(list((self.home / ".codex").rglob("*.jsonl"))))
            folder.mkdir(parents=True)
            path = folder / (ident + ".jsonl")
            path.write_text(json.dumps({"type": "session_meta", "payload": {"id": ident}}) + "\n")
            os.utime(path, (1700000000, 1700000000))
        self.env["CODEX_HOME"] = str(self.home / ".codex")
        self.assertEqual([item["id"] for item in self.command("list", "--platform", "codex", "--offset", "1", "--limit", "1", "--json")], ["b"])


class AgentWireTest(unittest.TestCase):
    def test_three_formats_and_ssh(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            fixtures = {
                home / ".claude/projects/p/demo.jsonl": [
                    {"type": "user", "message": {"content": "hello"}},
                    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Claude reply"}]}},
                ],
                home / ".codex/sessions/2026/09/23/rollout-codex-id.jsonl": [
                    {"type": "session_meta", "payload": {"id": "codex-id"}},
                    {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}},
                    {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Codex reply"}]}},
                    {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "AgentMessage", "content": [{"type": "Text", "text": "Codex reply"}]}}},
                ],
                home / ".pi/agent/sessions/p/demo_pi-id.jsonl": [
                    {"type": "session", "id": "pi-id", "cwd": "/tmp"},
                    {"type": "message", "id": "a", "parentId": None, "message": {"role": "user", "content": [{"type": "text", "text": "hello"}]}},
                    {"type": "message", "id": "b", "parentId": "a", "message": {"role": "assistant", "content": [{"type": "text", "text": "old branch"}]}},
                    {"type": "message", "id": "c", "parentId": "a", "message": {"role": "assistant", "content": [{"type": "text", "text": "Pi reply"}]}},
                ],
            }
            for path, records in fixtures.items():
                path.parent.mkdir(parents=True)
                path.write_text("".join(json.dumps(record) + "\n" for record in records))
            next_rollout = home / ".codex/sessions/2026/09/24/rollout-codex-id-next.jsonl"
            next_rollout.parent.mkdir(parents=True)
            next_rollout.write_text("".join(json.dumps(record) + "\n" for record in [
                {"type": "session_meta", "payload": {"id": "codex-id"}},
                {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Newer reply"}]}},
            ]))
            os.utime(next_rollout, (next_rollout.stat().st_mtime + 10, next_rollout.stat().st_mtime + 10))
            fake_bin = home / "bin"
            fake_bin.mkdir()
            ssh = fake_bin / "ssh"
            ssh.write_text("#!/bin/sh\nexec python3 -\n")
            ssh.chmod(0o755)
            for name in ("codex", "pi-mesh"):
                command = fake_bin / name
                command.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$AGENTWIRE_CAPTURE"\n')
                command.chmod(0o755)
            capture = home / "capture"
            env = dict(os.environ, HOME=str(home), PATH=str(fake_bin) + os.pathsep + os.environ["PATH"], AGENTWIRE_CAPTURE=str(capture))
            registry = home / ".pi/agent/pi-mesh/registry.jsonl"
            registry.parent.mkdir(parents=True)
            registry.write_text(json.dumps({"type": "upsert", "record": {"meshId": "session-managed", "rawSessionId": "pi-id", "sessionFile": str(next(path for path in fixtures if ".pi/" in str(path)))}}) + "\n")

            def command(*args):
                result = subprocess.run([sys.executable, str(CLI), *args], env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            def run(*args):
                return json.loads(command(*args))

            self.assertEqual({item["platform"] for item in run("list", "--json")}, {"claude", "codex", "pi"})
            for platform, path in zip(("claude", "codex", "pi"), fixtures):
                messages = run("read", str(path), "--json")["messages"]
                self.assertEqual([message["role"] for message in messages], ["user", "assistant"])
                self.assertEqual(messages[-1]["text"], platform.capitalize() + " reply")
            self.assertEqual(run("read", "codex:codex-id", "--json")["messages"][-1]["text"], "Newer reply")
            self.assertEqual(run("read", "codex://threads/codex-id", "--json")["messages"][-1]["text"], "Newer reply")
            self.assertEqual(len(run("read", "codex:codex-id", "--all", "--json")["messages"]), 3)
            self.assertEqual(len(run("list", "--platform", "codex", "--json")), 1)
            self.assertEqual(run("--host", "test-host", "read", "pi-id", "--json")["messages"][-1]["text"], "Pi reply")
            command("--host", "test-host", "send", "codex:codex-id", "check this")
            self.assertEqual(capture.read_text().splitlines(), ["queue", "--thread", "codex-id", "--message", "check this"])
            command("send", "pi:session-managed", "summarize")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "summarize"])
            command("send", "pi:session-managed", "later", "--delivery", "queue")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "later", "--delivery", "follow-up"])
            command("send", "pi:session-managed", "now", "--delivery", "steer")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "now", "--delivery", "steer"])
            command("send", "codex:codex-id", "later", "--delivery", "queue")
            self.assertEqual(capture.read_text().splitlines(), ["queue", "--thread", "codex-id", "--message", "later"])
            rejected = subprocess.run([sys.executable, str(CLI), "send", "codex:codex-id", "now", "--delivery", "steer"], env=env, text=True, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Codex CLI exposes queue only", rejected.stderr)


class AntigravityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.ag_home = self.home / ".gemini" / "antigravity"
        self.brain = self.ag_home / "brain"
        self.fake_bin = self.home / "bin"
        self.fake_bin.mkdir()
        ssh = self.fake_bin / "ssh"
        ssh.write_text("#!/bin/sh\nexec python3 -\n")
        ssh.chmod(0o755)
        self.capture = self.home / "capture"
        self.fake_agentapi = self.fake_bin / "agentapi"
        self.fake_agentapi.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "if os.environ.get('FAKE_AGENTAPI_MODE') == 'no_ls':\n"
            "    print(json.dumps({'error': 'ANTIGRAVITY_LS_ADDRESS is not set'}))\n"
            "    sys.exit(0)\n"
            "if os.environ.get('FAKE_AGENTAPI_MODE') == 'fail_exit':\n"
            "    print('boom', file=sys.stderr)\n"
            "    sys.exit(2)\n"
            "with open(os.environ['AGENTWIRE_CAPTURE'], 'w') as f:\n"
            "    for arg in sys.argv[1:]:\n"
            "        f.write(arg + '\\n')\n"
            "print(json.dumps({'response': {'ok': True}}))\n"
        )
        self.fake_agentapi.chmod(0o755)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            ANTIGRAVITY_HOME=str(self.ag_home),
            ANTIGRAVITY_AGENTAPI=str(self.fake_agentapi),
            ANTIGRAVITY_CONFIG_DIR=str(self.home / ".gemini" / "config"),
            AGENTWIRE_CAPTURE=str(self.capture),
            PATH=str(self.fake_bin) + os.pathsep + os.environ["PATH"],
        )
        self.env.pop("ANTIGRAVITY_LS_ADDRESS", None)
        self.env.pop("AGENTWIRE_ANTIGRAVITY_BRIDGE_SOCKET", None)

    def write_log(self, conv_id, filename, rows, trailing=""):
        logs = self.brain / conv_id / ".system_generated" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / filename
        path.write_text("".join(json.dumps(row) + "\n" for row in rows) + trailing)
        return path

    def command(self, *args, env=None, error=None):
        result = subprocess.run(
            [sys.executable, str(CLI), *args],
            env=env or self.env,
            text=True,
            capture_output=True,
        )
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_discovery_and_reading(self):
        full_rows = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:11Z",
                "content": (
                    "<USER_REQUEST>\nHello Antigravity\n</USER_REQUEST>\n"
                    "<ADDITIONAL_METADATA>\nlocal time\n</ADDITIONAL_METADATA>\n"
                    "<USER_SETTINGS_CHANGE>\nignored\n</USER_SETTINGS_CHANGE>"
                ),
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:12Z",
                "thinking": "internal thoughts",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:13Z",
                "content": "file1.py",
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "ERROR",
                "created_at": "2026-11-23T04:20:14Z",
                "error": "permission denied",
                "content": "command failed",
            },
            {
                "step_index": 4,
                "source": "SYSTEM",
                "type": "CHECKPOINT",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:15Z",
                "content": "internal checkpoint summary",
            },
            {
                "step_index": 5,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:16Z",
                "content": "Here is the reply.",
            },
            {
                "step_index": 6,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-23T04:20:17Z",
                "content": "Plain follow-up\n<ADDITIONAL_METADATA>\ntime\n</ADDITIONAL_METADATA>",
            },
        ]
        full_path = self.write_log("conv-full", "transcript_full.jsonl", full_rows, trailing='{"partial":')
        # Compact log in same conversation must not cause duplicate listing.
        self.write_log("conv-full", "transcript.jsonl", full_rows[:1])
        # Fallback to compact transcript when transcript_full.jsonl is absent.
        self.write_log("conv-compact", "transcript.jsonl", [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Compact q"},
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Compact a"},
        ])
        # Scratch JSONL files under brain/<id>/scratch must be ignored.
        scratch = self.brain / "conv-full" / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "temp.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "scratch"}}) + "\n")

        listed_all = json.loads(self.command("list", "--json"))
        listed_ag = json.loads(self.command("list", "--platform", "antigravity", "--json"))
        listed_agy = json.loads(self.command("list", "--platform", "agy", "--json"))
        self.assertEqual(listed_all, listed_ag)
        self.assertEqual(listed_ag, listed_agy)
        self.assertEqual({item["id"] for item in listed_ag}, {"conv-full", "conv-compact"})
        self.assertTrue(all(item["platform"] == "antigravity" for item in listed_ag))
        full_item = next(item for item in listed_ag if item["id"] == "conv-full")
        self.assertEqual(full_item["path"], str(full_path))

        for target in (
            "antigravity:conv-full",
            "agy:conv-full",
            "conversation://conv-full",
            str(full_path),
        ):
            read_conv = json.loads(self.command("read", target, "--all", "--json"))
            self.assertEqual(read_conv["session"]["id"], "conv-full")
            self.assertEqual(read_conv["session"]["platform"], "antigravity")
            self.assertEqual(
                [(m["role"], m["text"]) for m in read_conv["messages"]],
                [
                    ("user", "Hello Antigravity"),
                    ("assistant", "Here is the reply."),
                    ("user", "Plain follow-up"),
                ],
            )

        remote_tools = json.loads(
            self.command("--host", "test", "read", "agy:conv-full", "--all", "--tools", "--json")
        )
        self.assertEqual(
            [(m["role"], m.get("name"), m["text"]) for m in remote_tools["messages"]],
            [
                ("user", None, "Hello Antigravity"),
                ("tool_call", "run_command", '{"CommandLine": "ls"}'),
                ("tool_result", None, "file1.py"),
                ("tool_result", None, "ERROR: permission denied\ncommand failed"),
                ("assistant", None, "Here is the reply."),
                ("user", None, "Plain follow-up"),
            ],
        )
        compact_read = json.loads(self.command("read", "agy:conv-compact", "--json"))
        self.assertEqual([m["text"] for m in compact_read["messages"]], ["Compact q", "Compact a"])

    def test_direct_send_and_errors(self):
        self.write_log("conv-send", "transcript_full.jsonl", [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hi"},
        ])
        # Neither ANTIGRAVITY_LS_ADDRESS nor bridge socket -> helpful error.
        self.command("send", "agy:conv-send", "hello", error="install-antigravity-sidecar")

        env_ls = dict(self.env, ANTIGRAVITY_LS_ADDRESS="127.0.0.1:12345")
        self.command("send", "agy:conv-send", "hello direct", env=env_ls)
        self.assertEqual(self.capture.read_text().splitlines(), ["send-message", "conv-send", "hello direct"])

        self.command("--host", "test", "send", "antigravity:conv-send", "hello ssh", env=env_ls)
        self.assertEqual(self.capture.read_text().splitlines(), ["send-message", "conv-send", "hello ssh"])

        self.command("send", "agy:conv-send", "msg", "--delivery", "queue", env=env_ls,
                     error="does not expose --delivery")
        self.command("send", "agy:conv-send", "msg", "--delivery", "steer", env=env_ls,
                     error="does not expose --delivery")

        env_no_ls_err = dict(env_ls, FAKE_AGENTAPI_MODE="no_ls")
        self.command("send", "agy:conv-send", "msg", env=env_no_ls_err,
                     error="ANTIGRAVITY_LS_ADDRESS is not set")

        env_fail_exit = dict(env_ls, FAKE_AGENTAPI_MODE="fail_exit")
        self.command("send", "agy:conv-send", "msg", env=env_fail_exit, error="agentapi failed: boom")

    def test_bridge_and_sidecar_install(self):
        self.write_log("conv-bridge", "transcript_full.jsonl", [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hi"},
        ])
        sock_dir = tempfile.TemporaryDirectory(dir="/tmp", prefix="aw_")
        self.addCleanup(sock_dir.cleanup)
        sock_path = Path(sock_dir.name) / "b.sock"

        bridge_env = dict(
            self.env,
            ANTIGRAVITY_LS_ADDRESS="127.0.0.1:1",
            AGENTWIRE_ANTIGRAVITY_BRIDGE_SOCKET=str(sock_path),
        )
        proc = subprocess.Popen(
            [sys.executable, str(CLI), "antigravity-bridge"],
            env=bridge_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 5.0
            while not sock_path.exists():
                if proc.poll() is not None:
                    out, err = proc.communicate()
                    self.fail(f"Bridge exited early ({proc.returncode}): {out} {err}")
                if time.monotonic() >= deadline:
                    self.fail("Timed out waiting for Antigravity bridge socket")
                time.sleep(0.05)

            client_env = dict(self.env, AGENTWIRE_ANTIGRAVITY_BRIDGE_SOCKET=str(sock_path))
            client_env.pop("ANTIGRAVITY_LS_ADDRESS", None)

            self.command("send", "agy:conv-bridge", "hello via bridge", env=client_env)
            self.assertEqual(self.capture.read_text().splitlines(),
                             ["send-message", "conv-bridge", "hello via bridge"])

            self.command("--host", "test", "send", "antigravity:conv-bridge", "hello remote bridge", env=client_env)
            self.assertEqual(self.capture.read_text().splitlines(),
                             ["send-message", "conv-bridge", "hello remote bridge"])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

        self.assertFalse(sock_path.exists())

        out = self.command("install-antigravity-sidecar")
        sidecar_path = self.home / ".gemini" / "config" / "sidecars" / "agentwire-bridge" / "sidecar.json"
        self.assertTrue(sidecar_path.is_file())
        self.assertIn(str(sidecar_path), out)
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        self.assertEqual(sidecar["display_name"], "AgentWire Bridge")
        self.assertEqual(sidecar["restart_policy"], "always")
        self.assertEqual(sidecar["command"], sys.executable)
        self.assertEqual(sidecar["args"], [str(CLI.resolve()), "antigravity-bridge"])
        self.assertFalse((self.home / ".gemini" / "config" / "config.json").exists())

        self.command("--host", "test", "antigravity-bridge", error="must run locally")
        self.command("--host", "test", "install-antigravity-sidecar", error="must run locally")


class SkillInstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.fake_bin = self.home / "bin"
        self.fake_bin.mkdir()
        ssh = self.fake_bin / "ssh"
        ssh.write_text("#!/bin/sh\nexec python3 -\n")
        ssh.chmod(0o755)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            PATH=str(self.fake_bin),
            CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
            CODEX_HOME=str(self.home / ".codex"),
            ANTIGRAVITY_HOME=str(self.home / ".gemini" / "antigravity"),
            ANTIGRAVITY_CONFIG_DIR=str(self.home / ".gemini" / "config"),
            ANTIGRAVITY_AGENTAPI=str(self.home / "missing-agentapi"),
            AGENTWIRE_BIN_DIR=str(self.home / ".local" / "bin"),
        )
        self.source_dir = CLI.resolve().parent / "skills" / "agentwire"
        self.source_file = self.source_dir / "SKILL.md"

    def command(self, *args, cwd=None, error=None):
        result = subprocess.run(
            [sys.executable, str(CLI), *args],
            env=self.env,
            cwd=cwd,
            text=True,
            capture_output=True,
        )
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_auto_detection_dry_run_and_all_agents(self):
        # With no agent folders or binaries, auto-detect fails without --all-agents.
        self.command("install-skill", error="No known agents")

        # Create only ~/.claude folder and a codex binary (no ~/.codex folder).
        (self.home / ".claude").mkdir()
        codex_bin = self.fake_bin / "codex"
        codex_bin.write_text("#!/bin/sh\nexit 0\n")
        codex_bin.chmod(0o755)

        dry = json.loads(self.command("install-skill", "--dry-run", "--json"))
        self.assertEqual(dry["mode"], "copy")
        self.assertTrue(dry["dry_run"])
        detected_map = {item["agent"]: item for item in dry["detected"]}
        self.assertTrue(detected_map["claude"]["detected"])
        self.assertTrue(detected_map["claude"]["folder_exists"])
        self.assertTrue(detected_map["codex"]["detected"])
        self.assertFalse(detected_map["codex"]["folder_exists"])
        self.assertEqual(detected_map["codex"]["binary"], str(codex_bin))
        self.assertFalse(detected_map["antigravity"]["detected"])
        self.assertFalse(detected_map["agents"]["detected"])
        self.assertEqual([r["agent"] for r in dry["results"]], ["claude", "codex"])
        self.assertEqual([r["status"] for r in dry["results"]], ["would_install", "would_install"])
        self.assertFalse((self.home / ".claude" / "skills" / "agentwire" / "SKILL.md").exists())
        self.assertFalse((self.home / ".codex").exists())

        installed = json.loads(self.command("install-skill", "--json"))
        self.assertEqual(
            [(r["agent"], r["status"]) for r in installed["results"]],
            [("claude", "installed"), ("codex", "installed")],
        )
        for root in (".claude", ".codex"):
            target = self.home / root / "skills" / "agentwire" / "SKILL.md"
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), self.source_file.read_bytes())
        self.assertFalse((self.home / ".gemini" / "config" / "skills" / "agentwire").exists())
        self.assertFalse((self.home / ".agents" / "skills" / "agentwire").exists())

        # --all-agents installs all 4 targets regardless of detection.
        all_res = json.loads(self.command("install-skill", "--all-agents", "--json"))
        self.assertEqual(
            {r["agent"]: r["status"] for r in all_res["results"]},
            {"claude": "unchanged", "codex": "unchanged", "antigravity": "installed", "agents": "installed"},
        )
        self.assertTrue((self.home / ".gemini" / "config" / "skills" / "agentwire" / "SKILL.md").is_file())
        self.assertTrue((self.home / ".agents" / "skills" / "agentwire" / "SKILL.md").is_file())

    def test_idempotency_conflict_force_and_symlink(self):
        (self.home / ".claude").mkdir()
        first = json.loads(self.command("install-skill", "--agent", "claude", "--json"))
        self.assertEqual(first["results"][0]["status"], "installed")

        again = json.loads(self.command("install-skill", "--agent", "claude", "--json"))
        self.assertEqual(again["results"][0]["status"], "unchanged")

        target_file = self.home / ".claude" / "skills" / "agentwire" / "SKILL.md"
        target_file.write_text("locally modified\n", encoding="utf-8")
        self.command("install-skill", "--agent", "claude", error="Refusing to overwrite modified skill")

        forced = json.loads(self.command("install-skill", "--agent", "claude", "--force", "--json"))
        self.assertEqual(forced["results"][0]["status"], "updated")
        self.assertEqual(target_file.read_bytes(), self.source_file.read_bytes())

        # Switching from copy to --symlink requires --force.
        self.command("install-skill", "--agent", "claude", "--symlink", error="Refusing to overwrite existing path")
        sym = json.loads(self.command("install-skill", "--agent", "claude", "--symlink", "--force", "--json"))
        self.assertEqual(sym["mode"], "symlink")
        self.assertEqual(sym["results"][0]["status"], "updated")
        target_dir = self.home / ".claude" / "skills" / "agentwire"
        self.assertTrue(target_dir.is_symlink())
        self.assertEqual(target_dir.resolve(), self.source_dir.resolve())

        sym_again = json.loads(self.command("install-skill", "--agent", "claude", "--symlink", "--json"))
        self.assertEqual(sym_again["results"][0]["status"], "unchanged")

    def test_project_scope_dedup_link_bin_and_remote_rejection(self):
        repo = self.home / "repo"
        (repo / ".git").mkdir(parents=True)
        sub = repo / "nested" / "dir"
        sub.mkdir(parents=True)

        proj = json.loads(self.command("install-skill", "--scope", "project", "--all-agents", "--json", cwd=sub))
        self.assertEqual(proj["scope"], "project")
        self.assertEqual(len(proj["results"]), 3)
        ag_entry = next(r for r in proj["results"] if "antigravity" in r["agents"])
        self.assertEqual(ag_entry["agents"], ["antigravity", "agents"])
        self.assertEqual(Path(ag_entry["target"]), (repo / ".agents" / "skills" / "agentwire").resolve())
        self.assertTrue((repo / ".claude" / "skills" / "agentwire" / "SKILL.md").is_file())
        self.assertTrue((repo / ".codex" / "skills" / "agentwire" / "SKILL.md").is_file())
        self.assertTrue((repo / ".agents" / "skills" / "agentwire" / "SKILL.md").is_file())

        bin_res = json.loads(self.command("install-skill", "--agent", "agy", "--link-bin", "--json"))
        bin_link = self.home / ".local" / "bin" / "agentwire"
        self.assertEqual(bin_res["bin_link"]["status"], "linked")
        self.assertTrue(bin_link.is_symlink())
        self.assertEqual(bin_link.resolve(), CLI.resolve())

        bin_again = json.loads(self.command("install-skill", "--agent", "agy", "--link-bin", "--json"))
        self.assertEqual(bin_again["bin_link"]["status"], "unchanged")

        bin_link.unlink()
        bin_link.write_text("#!/bin/sh\n")
        self.command("install-skill", "--agent", "agy", "--link-bin", error="Refusing to overwrite existing file")
        bin_forced = json.loads(self.command("install-skill", "--agent", "agy", "--link-bin", "--force", "--json"))
        self.assertEqual(bin_forced["bin_link"]["status"], "linked")
        self.assertTrue(bin_link.is_symlink())

        self.command("--host", "test", "install-skill", error="must run locally")


if __name__ == "__main__":
    unittest.main()

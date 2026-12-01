import json
import os
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(__file__).with_name("agentwire")


class VersionTest(unittest.TestCase):
    def test_version_flag(self):
        result = subprocess.run([sys.executable, str(CLI), "--version"],
                                capture_output=True, text=True, check=True)
        self.assertRegex(result.stdout.strip(), r"^agentwire \d+\.\d+\.\d+$")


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
            self.assertEqual(capture.read_text().splitlines(), ["queue", "--thread", "codex-id", "--message=check this"])
            command("send", "pi:session-managed", "summarize")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "--message=summarize"])
            command("send", "pi:session-managed", "later", "--delivery", "queue")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "--message=later", "--delivery", "follow-up"])
            command("send", "pi:session-managed", "now", "--delivery", "steer")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "--message=now", "--delivery", "steer"])
            command("send", "pi:session-managed", "--", "- first item")
            self.assertEqual(capture.read_text().splitlines(), ["send", "session-managed", "--message=- first item"])
            command("send", "codex:codex-id", "later", "--delivery", "queue")
            self.assertEqual(capture.read_text().splitlines(), ["queue", "--thread", "codex-id", "--message=later"])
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
        both = json.loads(self.command("install-skill", "--agent", "codex,agents", "--dry-run", "--json"))
        self.assertEqual(len(both["warnings"]), 1)
        self.assertIn("Codex also reads .agents/skills", both["warnings"][0])
        linked = json.loads(self.command("install-skill", "--agent", "codex,agents", "--symlink", "--dry-run", "--json"))
        self.assertEqual(linked["warnings"], [])
        hint = self.command("install-skill", "--agent", "claude", "--dry-run")
        self.assertIn("conflict", hint)
        self.assertIn("rerun with --force", hint)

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
        self.assertFalse(bin_again["bin_link"]["on_path"])
        warned = self.command("install-skill", "--agent", "agy", "--link-bin", "--dry-run")
        self.assertIn("is not on PATH", warned)
        self.assertIn('export PATH="' + str(bin_link.parent) + ':$PATH"', warned)
        self.env["PATH"] = str(bin_link.parent) + os.pathsep + str(self.fake_bin)
        quiet = self.command("install-skill", "--agent", "agy", "--link-bin", "--dry-run")
        self.assertNotIn("is not on PATH", quiet)
        self.env["PATH"] = str(self.fake_bin)

        bin_link.unlink()
        bin_link.write_text("#!/bin/sh\n")
        self.command("install-skill", "--agent", "agy", "--link-bin", error="Refusing to overwrite existing file")
        bin_forced = json.loads(self.command("install-skill", "--agent", "agy", "--link-bin", "--force", "--json"))
        self.assertEqual(bin_forced["bin_link"]["status"], "linked")
        self.assertTrue(bin_link.is_symlink())

        self.command("--host", "test", "install-skill", error="must run locally")


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    return path


class AttributionTest(unittest.TestCase):
    """Who said what: human turns, injected context, notifications, peers, summaries."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.env = dict(os.environ, HOME=str(self.home), CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
                        CODEX_HOME=str(self.home / ".codex"))

    def run_cli(self, *args):
        result = subprocess.run([sys.executable, str(CLI), *args], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def read(self, *args):
        return json.loads(self.run_cli("read", *args, "--json"))["messages"]

    def test_pi_failed_turns_show_as_errors(self):
        path = write_jsonl(self.home / ".pi/agent/sessions/p/demo_pi-err.jsonl", [
            {"type": "session", "id": "pi-err", "cwd": "/tmp"},
            {"type": "message", "id": "a", "parentId": None, "message": {"role": "user", "content": [{"type": "text", "text": "first"}]}},
            {"type": "message", "id": "b", "parentId": "a", "message": {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "auth expired"}},
            {"type": "message", "id": "c", "parentId": "b", "message": {"role": "user", "content": [{"type": "text", "text": "second"}]}},
            {"type": "message", "id": "d", "parentId": "c", "message": {"role": "assistant", "content": [{"type": "text", "text": "partial"}], "stopReason": "aborted"}},
        ])
        messages = self.read(str(path), "--all")
        self.assertEqual([(m["role"], m["text"]) for m in messages],
                         [("user", "first"), ("error", "auth expired"), ("user", "second"),
                          ("assistant", "partial"), ("error", "Turn aborted")])
        self.assertEqual(messages[1]["recorded_role"], "assistant")

    def test_claude_roles_queued_prompts_and_peers(self):
        def row(uuid, parent, kind="user", content="", **extra):
            return dict(type=kind, uuid=uuid, parentUuid=parent, message={"content": content}, **extra)

        path = write_jsonl(self.home / ".claude/projects/p/claude-roles.jsonl", [
            row("u1", None, content=[
                {"type": "text", "text": "<system-reminder>\nharness note\n</system-reminder>"},
                {"type": "text", "text": "please fix the parser"}], origin={"kind": "human"}),
            row("a1", "u1", "assistant", [{"type": "text", "text": "on it"}]),
            row("n1", "a1", content="<task-notification>\n<status>done</status>\n</task-notification>",
                origin={"kind": "task-notification", "producer": "session-task"}),
            row("p1", "n1", content="hello from a peer", isMeta=True,
                origin={"kind": "peer", "from": "local_x", "name": "builder"}),
            row("m1", "p1", content="hidden meta", isMeta=True),
            row("s1", "m1", content="This session is being continued...", isCompactSummary=True),
            row("q0", "s1", content="quote: <system-reminder> is a tag", origin={"kind": "human"}),
            row("old", "q0", content="<task-notification>legacy</task-notification>"),
            row("a2", "old", "assistant", [{"type": "text", "text": "noted"}]),
            {"type": "attachment", "uuid": "q1", "parentUuid": "a2",
             "attachment": {"type": "queued_command", "prompt": "<task-notification>bg</task-notification>",
                            "origin": {"kind": "task-notification"}}},
            {"type": "attachment", "uuid": "q2", "parentUuid": "q1",
             "attachment": {"type": "queued_command", "prompt": "also check the docs",
                            "origin": {"kind": "human"}}},
        ])
        messages = self.read(str(path), "--all")
        self.assertEqual([(m["role"], m.get("name")) for m in messages], [
            ("context", None), ("user", None), ("assistant", None), ("notification", "task"),
            ("agent", "builder"), ("summary", "compaction"), ("user", None), ("notification", "task"),
            ("assistant", None), ("notification", "task"), ("user", None)])
        self.assertEqual(messages[1]["text"], "please fix the parser")
        self.assertEqual(messages[6]["text"], "quote: <system-reminder> is a tag")
        # A trailing queued prompt is the selected leaf and keeps its recorded type.
        self.assertEqual(messages[-1]["text"], "also check the docs")
        self.assertEqual(messages[-1]["recorded_role"], "queued_command")
        self.assertNotIn("hidden meta", [m["text"] for m in messages])
        # --last counts only user, assistant and agent turns.
        self.assertEqual([m["role"] for m in self.read(str(path), "--last", "2")],
                         ["assistant", "notification", "user"])

    def test_codex_context_agent_messages_and_subagents(self):
        rollouts = self.home / ".codex/sessions/2026/11/30"
        write_jsonl(rollouts / "rollout-main-id.jsonl", [
            {"type": "session_meta", "payload": {"id": "main-id", "source": "vscode"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "# AGENTS.md instructions for /repo\n\n<INSTRUCTIONS>\nbe brief\n</INSTRUCTIONS>"},
                {"type": "input_text", "text": "<environment_context>\n  <cwd>/repo</cwd>\n</environment_context>"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "why does <environment_context> show up?"}]}},
            {"type": "event_msg", "payload": {"type": "item_completed", "item": {
                "type": "UserMessage", "content": [{"type": "text", "text": "why does <environment_context> show up?"}]}}},
            {"type": "response_item", "payload": {"type": "agent_message", "author": "/root/review",
                                                   "recipient": "/root", "content": [
                {"type": "input_text", "text": "review done"}, {"type": "encrypted_content"}]}},
            {"type": "response_item", "payload": {"type": "agent_message", "author": "/root/spec", "recipient": "/root",
                                                   "content": [
                {"type": "input_text", "text": "Message Type: MESSAGE\nTask name: /root\nSender: /root/spec\nPayload:\n"},
                {"type": "encrypted_content"}]}},
            {"type": "response_item", "payload": {"type": "agent_message", "author": "/root/spec", "recipient": "/root",
                                                   "content": [{"type": "input_text", "text":
                "Message Type: FINAL_ANSWER\nTask name: /root\nSender: /root/spec\nPayload:\nNo findings."}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "answer"}]}},
        ])
        write_jsonl(rollouts / "rollout-sub-id.jsonl", [
            {"type": "session_meta", "payload": {"id": "sub-id", "source": {"subagent": {"name": "x"}},
                                                  "forked_from_id": "main-id"}},
        ])
        write_jsonl(rollouts / "rollout-fork-id.jsonl", [
            {"type": "session_meta", "payload": {"id": "fork-id", "source": "cli", "forked_from_id": "main-id"}},
        ])
        messages = self.read("codex:main-id", "--all")
        self.assertEqual([(m["role"], m.get("name")) for m in messages], [
            ("context", None), ("context", None), ("user", None), ("agent", "/root/review -> /root"),
            ("agent", "/root/spec -> /root"), ("agent", "/root/spec -> /root"), ("assistant", None)])
        self.assertEqual(messages[2]["text"], "why does <environment_context> show up?")
        self.assertEqual(messages[3]["text"], "review done")
        self.assertEqual(messages[4]["text"], "(message content is encrypted)")
        self.assertEqual(messages[5]["text"], "[final answer] No findings.")
        listed = {item["id"] for item in json.loads(self.run_cli("list", "--platform", "codex", "--json"))}
        self.assertEqual(listed, {"main-id", "fork-id"})  # A human fork is not a subagent.
        listed_all = json.loads(self.run_cli("list", "--platform", "codex", "--all", "--json"))
        self.assertIn("sub-id", {item["id"] for item in listed_all})
        self.assertTrue(next(item for item in listed_all if item["id"] == "sub-id")["subagent"])

    def test_list_skips_files_that_vanish(self):
        project = self.home / ".claude/projects/p"
        write_jsonl(project / "live.jsonl", [{"type": "user", "sessionId": "live", "message": {"content": "hi"}}])
        (project / "gone.jsonl").symlink_to(project / "missing-target.jsonl")
        listed = json.loads(self.run_cli("list", "--json"))
        self.assertEqual([item["id"] for item in listed], ["live"])


class AntigravityRetryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.env = dict(os.environ, HOME=str(self.home), ANTIGRAVITY_HOME=str(self.home / "ag"))

    def read(self, rows):
        write_jsonl(self.home / "ag/brain/conv/.system_generated/logs/transcript_full.jsonl", rows)
        result = subprocess.run([sys.executable, str(CLI), "read", "agy:conv", "--all", "--tools", "--json"],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [(m["role"], m["text"]) for m in json.loads(result.stdout)["messages"]]

    @staticmethod
    def step(index, kind, content="", **extra):
        source = "USER_EXPLICIT" if kind == "USER_INPUT" else "MODEL"
        return dict(step_index=index, source=source, type=kind, status="DONE", content=content, **extra)

    def test_retry_drops_failed_attempt_including_longer_stale_suffix(self):
        step = self.step
        messages = self.read([
            step(0, "USER_INPUT", "<USER_REQUEST>first</USER_REQUEST>"),
            step(1, "PLANNER_RESPONSE", "reply one"),
            step(2, "USER_INPUT", "<USER_REQUEST>second</USER_REQUEST>"),
            step(3, "PLANNER_RESPONSE", "partial"),
            step(4, "GENERIC", "tool output"),
            step(5, "ERROR_MESSAGE", "failed", error="model overloaded"),
            # Retry: steps 2-3 are rewritten and the attempt ends sooner than the failed one.
            step(2, "USER_INPUT", "<USER_REQUEST>second, retried</USER_REQUEST>"),
            step(3, "PLANNER_RESPONSE", "reply two"),
            step(3, "PLANNER_RESPONSE", "reply two"),  # Exact duplicate.
        ])
        self.assertEqual(messages, [("user", "first"), ("assistant", "reply one"),
                                    ("user", "second, retried"), ("assistant", "reply two")])

    def test_same_prompt_retry_ending_after_input(self):
        step = self.step
        messages = self.read([
            step(0, "USER_INPUT", "<USER_REQUEST>go</USER_REQUEST>", created_at="2026-11-30T01:00:00Z"),
            step(1, "PLANNER_RESPONSE", "first try", created_at="2026-11-30T01:00:01Z"),
            step(2, "ERROR_MESSAGE", "failed", error="overloaded", created_at="2026-11-30T01:00:02Z"),
            # Retry with the identical prompt; only the timestamp differs, and the log ends here.
            step(0, "USER_INPUT", "<USER_REQUEST>go</USER_REQUEST>", created_at="2026-11-30T01:00:30Z"),
        ])
        self.assertEqual(messages, [("user", "go")])

    def test_error_without_retry_is_shown(self):
        step = self.step
        messages = self.read([
            step(0, "USER_INPUT", "<USER_REQUEST>go</USER_REQUEST>"),
            step(1, "ERROR_MESSAGE", "failed", error="model overloaded"),
        ])
        self.assertEqual(messages, [("user", "go"), ("error", "model overloaded\nfailed")])


class SendLookupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        write_jsonl(self.home / ".codex/sessions/2026/11/30/rollout-c-id.jsonl",
                    [{"type": "session_meta", "payload": {"id": "c-id"}}])
        self.capture = self.home / "capture"
        self.env = dict(os.environ, HOME=str(self.home), CODEX_HOME=str(self.home / ".codex"),
                        AGENTWIRE_CAPTURE=str(self.capture), PATH="/usr/bin:/bin",
                        AGENTWIRE_TOOL_DIRS=str(self.home / ".local/bin"))
        self.env.pop("AGENTWIRE_CODEX", None)

    def fake(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$AGENTWIRE_CAPTURE"\n')
        path.chmod(0o755)
        return path

    def send(self, *args, env=None):
        return subprocess.run([sys.executable, str(CLI), "send", "codex:c-id", *args],
                              env=env or self.env, text=True, capture_output=True)

    def test_user_bin_fallback_override_and_leading_dash(self):
        # Not on the minimal PATH, but in ~/.local/bin as a non-login SSH shell would see it.
        self.fake(self.home / ".local/bin/codex")
        result = self.send("--", "-starts with a dash")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.capture.read_text().splitlines(),
                         ["queue", "--thread", "c-id", "--message=-starts with a dash"])

        override = self.fake(self.home / "elsewhere/codex-custom")
        result = self.send("via override", env=dict(self.env, AGENTWIRE_CODEX=str(override)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.capture.read_text().splitlines()[-1], "--message=via override")

        result = self.send("x", env=dict(self.env, AGENTWIRE_CODEX=str(self.home / "nope")))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AGENTWIRE_CODEX points to", result.stderr)

    def test_missing_tool_names_override(self):
        result = self.send("x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("set AGENTWIRE_CODEX", result.stderr)


class InstallSafetyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        # Work on a copy so a failed guard can never touch the real bundled skill.
        self.checkout = self.home / "checkout"
        (self.checkout / "skills/agentwire").mkdir(parents=True)
        self.cli = self.checkout / "agentwire"
        self.cli.write_bytes(CLI.read_bytes())
        self.cli.chmod(0o755)
        self.source = self.checkout / "skills/agentwire/SKILL.md"
        self.source.write_text("---\nname: agentwire\n---\nskill\n")
        self.env = dict(os.environ, HOME=str(self.home), PATH="/usr/bin:/bin",
                        CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"),
                        ANTIGRAVITY_HOME=str(self.home / ".gemini/antigravity"),
                        ANTIGRAVITY_CONFIG_DIR=str(self.home / ".gemini/config"),
                        ANTIGRAVITY_AGENTAPI=str(self.home / "missing"),
                        AGENTWIRE_BIN_DIR=str(self.home / ".local/bin"))

    def run_cli(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, str(self.cli), *args], env=env or self.env, cwd=cwd,
                              text=True, capture_output=True)

    def test_force_never_deletes_unrecognised_content(self):
        target = self.home / ".claude/skills/agentwire"
        target.mkdir(parents=True)
        (target / "SKILL.md").write_text("mine\n")
        (target / "notes.md").write_text("keep me\n")
        dry = json.loads(self.run_cli("install-skill", "--agent", "claude", "--symlink", "--force",
                                      "--dry-run", "--json").stdout)
        self.assertEqual(dry["results"][0]["status"], "conflict")
        result = self.run_cli("install-skill", "--agent", "claude", "--symlink", "--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("contains files other than SKILL.md", result.stderr)
        self.assertEqual((target / "notes.md").read_text(), "keep me\n")

        bin_dir = self.home / ".local/bin/agentwire"
        (bin_dir / "keep").mkdir(parents=True)
        result = self.run_cli("install-skill", "--agent", "codex", "--link-bin", "--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to replace directory", result.stderr)
        self.assertTrue((bin_dir / "keep").is_dir())

    def test_target_resolving_to_bundled_source_is_refused(self):
        env = dict(self.env, CLAUDE_CONFIG_DIR=str(self.checkout))
        result = self.run_cli("install-skill", "--agent", "claude", "--symlink", "--force", env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bundled skill source", result.stderr)
        self.assertTrue(self.source.is_file() and not self.source.parent.is_symlink())

    def test_symlinked_parent_overlap_and_no_partial_install(self):
        link = self.home / "config-link"
        link.symlink_to(self.checkout)
        result = self.run_cli("install-skill", "--agent", "claude", "--symlink", "--force",
                              env=dict(self.env, CLAUDE_CONFIG_DIR=str(link)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bundled skill source", result.stderr)
        self.assertTrue(self.source.is_file() and not self.source.parent.is_symlink())

        codex_target = self.home / ".codex/skills/agentwire/SKILL.md"
        codex_target.parent.mkdir(parents=True)
        codex_target.write_text("locally modified\n")
        result = self.run_cli("install-skill", "--agent", "claude,codex", "--link-bin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nothing was installed", result.stderr)
        self.assertFalse((self.home / ".claude/skills/agentwire").exists())
        self.assertFalse((self.home / ".local/bin/agentwire").exists())
        self.assertEqual(codex_target.read_text(), "locally modified\n")

    def test_project_root_prefers_git_and_never_home(self):
        repo = self.home / "work/repo"
        (repo / ".git").mkdir(parents=True)
        nested = repo / "pkg"
        (nested / ".claude").mkdir(parents=True)  # A nearer config folder must not win over the Git root.
        out = json.loads(self.run_cli("install-skill", "--scope", "project", "--agent", "claude", "--json",
                                      cwd=nested).stdout)
        self.assertEqual(Path(out["results"][0]["target"]), (repo / ".claude/skills/agentwire").resolve())

        loose = self.home / "work/loose"
        loose.mkdir(parents=True)
        out = json.loads(self.run_cli("install-skill", "--scope", "project", "--agent", "claude", "--json",
                                      cwd=loose).stdout)
        self.assertEqual(Path(out["results"][0]["target"]), (loose / ".claude/skills/agentwire").resolve())

        (self.home / ".claude").mkdir(exist_ok=True)
        result = self.run_cli("install-skill", "--scope", "project", "--agent", "claude", cwd=self.home)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("home folder", result.stderr)


class BridgeOwnershipTest(unittest.TestCase):
    def setUp(self):
        self.sock_dir = tempfile.TemporaryDirectory(dir="/tmp", prefix="aw_")
        self.addCleanup(self.sock_dir.cleanup)
        self.sock = Path(self.sock_dir.name) / "b.sock"
        self.env = dict(os.environ, HOME=self.sock_dir.name, AGENTWIRE_ANTIGRAVITY_BRIDGE_SOCKET=str(self.sock),
                        ANTIGRAVITY_LS_ADDRESS="127.0.0.1:1")

    def start(self):
        proc = subprocess.Popen([sys.executable, str(CLI), "antigravity-bridge"], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(), proc.stderr.close()))
        return proc

    def wait_for_socket(self, proc):
        deadline = time.monotonic() + 5
        while not self.sock.exists():
            self.assertIsNone(proc.poll(), "bridge exited early")
            self.assertLess(time.monotonic(), deadline, "bridge socket never appeared")
            time.sleep(0.05)

    def bridge_error(self):
        result = subprocess.run([sys.executable, str(CLI), "antigravity-bridge"], env=self.env,
                                text=True, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def test_refuses_regular_file_and_live_socket(self):
        self.sock.write_text("not a socket")
        self.assertIn("is not a socket", self.bridge_error())
        self.assertEqual(self.sock.read_text(), "not a socket")
        self.sock.unlink()

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
            other.bind(str(self.sock))
            other.listen(1)
            self.assertIn("already listening", self.bridge_error())
            self.assertTrue(self.sock.exists())
        self.sock.unlink()

    def test_second_bridge_refused_and_cleanup_spares_foreign_socket(self):
        first = self.start()
        self.wait_for_socket(first)
        self.assertIn("already running", self.bridge_error())
        # Replace the socket underneath the running bridge; on exit it must not remove the newcomer.
        self.sock.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as newcomer:
            newcomer.bind(str(self.sock))
            first.terminate()
            first.wait(timeout=5)
            self.assertTrue(self.sock.exists())
        self.sock.unlink()

    def test_probe_errors_other_than_refused_keep_the_socket(self):
        import importlib.machinery
        import importlib.util
        from unittest import mock
        loader = importlib.machinery.SourceFileLoader("agentwire_module", str(CLI))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(self.sock))  # A real socket file with no listener.
        for error in (PermissionError(13, "Permission denied"), socket.timeout("timed out")):
            class Probe(socket.socket):
                def connect(self, address, error=error):
                    raise error
            with mock.patch.object(module.socket, "socket", Probe):
                with self.assertRaises(ValueError) as caught:
                    module._claim_bridge_socket(self.sock)
            self.assertIn("leaving it alone", str(caught.exception))
            self.assertTrue(self.sock.exists())

    def test_stale_socket_is_replaced(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(self.sock))
        proc = self.start()
        deadline = time.monotonic() + 5
        while True:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.connect(str(self.sock))
                    client.sendall(b'{"action": "ping"}\n')
                    self.assertIn(b'"ok": true', client.recv(4096))
                break
            except OSError:
                self.assertIsNone(proc.poll(), "bridge exited early")
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)


class ReportTest(unittest.TestCase):
    """agentwire report: window filtering, de-duplication, profiles and the run folder."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.reports = self.home / "reports"
        self.env = dict(os.environ, HOME=str(self.home), CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
                        CODEX_HOME=str(self.home / ".codex"), AGENTWIRE_REPORTS_DIR=str(self.reports),
                        CLAUDE_DESKTOP_SESSIONS_DIR=str(self.home / "no-desktop"),
                        ANTIGRAVITY_HOME=str(self.home / "no-antigravity"), TZ="Asia/Bangkok")
        # Bangkok is UTC+7 all year, so 2026-11-30 runs from 2026-11-29T17:00Z to 2026-11-30T17:00Z.

        def claude(ident, parent, kind, text, at, **extra):
            return dict(type=kind, uuid=ident, parentUuid=parent, timestamp=at, cwd="/work/alpha",
                        message={"role": kind, "content": text}, **extra)

        history = [
            claude("u1", None, "user", "before the window", "2026-11-29T16:30:00.000Z"),
            claude("a1", "u1", "assistant", "early reply", "2026-11-29T16:31:00.000Z"),
            claude("u2", "a1", "user", "plan the release", "2026-11-30T02:00:00.000Z"),
            claude("c1", "u2", "user", "<system-reminder>context-marker</system-reminder>", "2026-11-30T02:01:00.000Z"),
            claude("a2", "c1", "assistant", "release planned", "2026-11-30T02:05:00.000Z"),
        ]
        write_jsonl(self.home / ".claude/projects/p/claude-a.jsonl", history + [
            {"type": "system", "subtype": "compact_boundary", "uuid": "b1", "parentUuid": None,
             "logicalParentUuid": "a2", "timestamp": "2026-11-30T05:00:00.000Z"},
            claude("s1", "b1", "user", "summary of earlier work", "2026-11-30T05:00:01.000Z", isCompactSummary=True),
            claude("u3", "s1", "user", "ship it", "2026-11-30T06:00:00.000Z"),
            claude("a3", "u3", "assistant", "shipped", "2026-11-30T06:01:00.000Z"),
        ])
        # An older transcript holding the same history (as after a rewind) must not count it twice.
        # The newest transcript owns shared messages, so make the copy older.
        copy = write_jsonl(self.home / ".claude/projects/p/claude-b.jsonl", history)
        older = (self.home / ".claude/projects/p/claude-a.jsonl").stat().st_mtime - 60
        os.utime(copy, (older, older))
        meta = {"timestamp": "2026-11-30T03:00:00.000Z", "type": "session_meta"}
        write_jsonl(self.home / ".codex/sessions/2026/11/30/rollout-codex-main.jsonl", [
            dict(meta, payload={"id": "codex-main", "cwd": "/work/beta"}),
            {"timestamp": "2026-11-30T03:00:00.000Z", "type": "response_item",
             "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix the bug"}]}},
            {"timestamp": "2026-11-30T03:05:00.000Z", "type": "response_item",
             "payload": {"type": "agent_message", "author": "/root/x", "recipient": "/root", "content": [
                 {"type": "input_text", "text": "Message Type: MESSAGE\nTask name: /root\nSender: /root/x\nPayload:\n"},
                 {"type": "encrypted_content"}]}},
            {"timestamp": "2026-11-30T03:10:00.000Z", "type": "response_item",
             "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "fixed"}]}},
        ])
        write_jsonl(self.home / ".codex/sessions/2026/11/30/rollout-codex-sub.jsonl", [
            dict(meta, payload={"id": "codex-sub", "cwd": "/work/beta", "source": {"subagent": {"name": "x"}}}),
            {"timestamp": "2026-11-30T03:05:00.000Z", "type": "response_item",
             "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "subagent work"}]}},
        ])
        write_jsonl(self.home / ".pi/agent/sessions/p/demo_pi-r.jsonl", [
            {"type": "session", "id": "pi-r", "cwd": "/work/gamma", "timestamp": "2026-11-30T10:00:00.000Z"},
            {"type": "message", "id": "m1", "parentId": None, "timestamp": "2026-11-30T10:00:00.000Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "write the docs"}]}},
        ])

    def run_cli(self, *args, error=None):
        result = subprocess.run([sys.executable, str(CLI), *args], env=self.env, text=True, capture_output=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def report(self, *args):
        return json.loads(self.run_cli("report", *args, "--json"))

    def test_daily_window_roles_duplicates_and_compaction(self):
        data = self.report("daily", "--date", "2026-11-30")
        folder = Path(data["folder"])
        self.assertEqual(folder, self.reports / "2026-11-30_daily")
        self.assertEqual(data["window"]["since"], "2026-11-30T00:00:00+07:00")
        self.assertEqual(data["totals"], {"sessions": 3, "projects": 3, "requests": 4})
        self.assertEqual(sorted(item["platform"] for item in data["sessions"]), ["claude", "codex", "pi"])
        self.assertGreaterEqual(data["skipped"]["duplicate_messages"], 2)
        digest = (folder / "digest.md").read_text()
        for expected in ("plan the release", "release planned", "ship it", "fix the bug", "write the docs"):
            self.assertIn(expected, digest)
        self.assertEqual(digest.count("plan the release"), 1)
        self.assertNotIn("encrypted", digest)
        self.assertNotIn("Message Type", digest)
        for absent in ("before the window", "context-marker", "summary of earlier work", "subagent work"):
            self.assertNotIn(absent, digest)
        # read still starts at the compaction summary; only report crosses it.
        read = self.run_cli("read", str(self.home / ".claude/projects/p/claude-a.jsonl"), "--all")
        self.assertNotIn("plan the release", read)

    def test_run_folder_profiles_and_permissions(self):
        data = self.report("daily", "--date", "2026-11-30")
        folder = Path(data["folder"])
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ["digest.md", "profile.md", "sources.json"])
        self.assertEqual(stat_mode(folder), 0o700)
        self.assertEqual(stat_mode(folder / "digest.md"), 0o600)
        profiles = self.reports / "profiles"
        self.assertEqual(sorted(path.stem for path in profiles.glob("*.md")), ["daily", "monthly", "weekly"])
        self.assertEqual((folder / "profile.md").read_text(), (profiles / "daily.md").read_text())
        (profiles / "alpha-only.md").write_text("---\nperiod: day\nstyle: narrative\ninclude: alpha\n---\nOnly alpha.\n")
        custom = self.report("alpha-only", "--date", "2026-11-30")
        self.assertEqual([item["project"] for item in custom["sessions"]], ["/work/alpha"])
        self.assertEqual(custom["profile"]["style"], "narrative")
        flagged = self.report("daily", "--date", "2026-11-30", "--project", "beta", "--out", str(self.home / "elsewhere"))
        self.assertEqual([item["platform"] for item in flagged["sessions"]], ["codex"])
        self.assertTrue((self.home / "elsewhere" / "digest.md").is_file())
        listing = self.run_cli("report", "--list-profiles")
        self.assertIn("alpha-only", listing)
        self.run_cli("report", "standup", error="is a style, not a profile: use 'daily'")
        self.run_cli("report", "Bad Name", error="Profile names use")
        self.assertIn("Create", self.run_cli("report", "missing", error="No profile"))
        self.run_cli("--host", "test", "report", error="report runs locally")

    def test_antigravity_project_and_title_from_summaries(self):
        import sqlite3
        home = self.home / "agy"
        self.env["ANTIGRAVITY_HOME"] = str(home)
        write_jsonl(home / "brain/conv-1/.system_generated/logs/transcript_full.jsonl", [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
             "created_at": "2026-11-30T04:00:00Z", "content": "<USER_REQUEST>\nreview the diff\n</USER_REQUEST>"},
        ])
        connection = sqlite3.connect(str(home / "conversation_summaries.db"))
        connection.execute("CREATE TABLE conversation_summaries (conversation_id text, title text, workspace_uris text)")
        connection.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                           ("conv-1", "Diff review", '["file:///work/delta%20one"]'))
        connection.commit()
        connection.close()
        data = self.report("daily", "--date", "2026-11-30")
        agy = next(item for item in data["sessions"] if item["platform"] == "antigravity")
        self.assertEqual((agy["project"], agy["title"]), ("/work/delta one", "Diff review"))
        (home / "conversation_summaries.db").write_text("not a database")
        broken = self.report("daily", "--date", "2026-11-30")
        agy = next(item for item in broken["sessions"] if item["platform"] == "antigravity")
        self.assertEqual(agy["project"], "(project unknown)")

    def test_weekly_lists_earlier_reports_and_caps_turns(self):
        daily = Path(self.report("daily", "--date", "2026-11-30")["folder"])
        (daily / "report.md").write_text("Daily summary\n")
        weekly = self.report("weekly", "--date", "2026-11-30")
        self.assertEqual(Path(weekly["folder"]).name, "2026-W49_weekly")
        self.assertEqual(weekly["earlier_reports"], [str(daily / "report.md")])
        capped = self.report("daily", "--date", "2026-11-30", "--max-turns", "1")
        claude = next(item for item in capped["sessions"] if item["platform"] == "claude")
        self.assertEqual((claude["turns"], claude["omitted_turns"]), (2, 1))
        custom = self.report("daily", "--since", "2026-11-30", "--until", "2026-11-30")
        self.assertEqual(custom["window"]["until"], "2026-12-01T00:00:00+07:00")
        self.assertEqual(custom["totals"]["requests"], 4)
        self.run_cli("report", "daily", "--date", "2026-11-30", "--since", "2026-11-29", error="not both")


def stat_mode(path):
    return path.stat().st_mode & 0o777


if __name__ == "__main__":
    unittest.main()

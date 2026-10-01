import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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


if __name__ == "__main__":
    unittest.main()

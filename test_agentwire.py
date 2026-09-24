import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("agentwire")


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

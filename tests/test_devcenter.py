"""Fase 7: Development Center — git, sessões de agentes pelos hooks e a rota do hook.

    python -m unittest tests.test_devcenter
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link.devcenter import DevCenter, parse_status_header  # noqa: E402
from test_link import LinkTestBase  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class StatusHeaderTest(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(parse_status_header("## main...origin/main [ahead 2, behind 1]"),
                         {"branch": "main", "upstream": "origin/main", "ahead": 2, "behind": 1})
        self.assertEqual(parse_status_header("## feat/x"), {"branch": "feat/x", "upstream": None, "ahead": 0, "behind": 0})
        self.assertEqual(parse_status_header("## No commits yet on main")["branch"], "main")
        self.assertIsNone(parse_status_header("lixo")["branch"])


class AgentStateTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.dc = DevCenter(None, publish=lambda t, p: self.events.append((t, p)), log=lambda m: None)

    def test_lifecycle_and_attention(self):
        base = {"tool": "claude-code", "session_id": "sessao-real-123", "project": "JARVIS"}
        self.dc.hook({**base, "event": "SessionStart", "model": "claude-opus-5-5", "source": "startup"})
        a = self.dc.agent_list()[0]
        self.assertEqual((a["state"], a["model"], a["project"]), ("working", "claude-opus-5-5", "JARVIS"))
        self.assertNotEqual(a["id"], "sessao-real-123")          # id real não é exposto
        self.dc.hook({**base, "event": "Notification", "notification_type": "permission_prompt"})
        self.assertEqual(self.dc.agent_list()[0]["state"], "waiting_permission")
        self.assertEqual(self.events[-1][0], "dev.attention")
        self.dc.hook({**base, "event": "Stop"})
        self.assertEqual(self.dc.agent_list()[0]["state"], "idle")

    def test_codex_and_validation(self):
        self.dc.hook({"tool": "codex", "session_id": "t1", "event": "agent-turn-complete", "project": "api"})
        self.assertEqual(self.dc.agent_list()[0]["state"], "idle")
        with self.assertRaises(ValueError):
            self.dc.hook({"tool": "outro", "session_id": "x"})
        with self.assertRaises(ValueError):
            self.dc.hook({"tool": "codex"})

    def test_repos_reads_this_repository(self):
        with mock.patch.dict(os.environ, {"JARVIS_DEV_REPOS": str(ROOT)}):
            repos = self.dc.repos()
        if not self.dc.git:
            self.skipTest("git ausente")
        self.assertTrue(repos[0]["ok"])
        self.assertTrue(repos[0]["branch"])
        self.assertTrue(repos[0]["commits"])


class HookRouteTest(LinkTestBase):
    def test_hook_needs_local_key(self):
        st, _ = self.raw("POST", "/api/v1/dev/hook", body=b'{"tool":"codex","session_id":"a"}',
                         headers={"Content-Type": "application/json"})
        self.assertEqual(st, 401)
        st, _ = self.raw("POST", "/api/v1/dev/hook", body=b'{"tool":"codex","session_id":"a"}',
                         headers={"Content-Type": "application/json", "X-JARVIS-Hook": "errada" * 5})
        self.assertEqual(st, 401)
        st, _ = self.raw("POST", "/api/v1/dev/hook", body=b'{"tool":"codex","session_id":"a","event":"x"}',
                         headers={"Content-Type": "application/json", "X-JARVIS-Hook": self.svc.dev.hook_key},
                         port=self.lan_port)
        self.assertEqual(st, 401)   # nunca pelo Wi-Fi

    def test_script_end_to_end(self):
        """O script real, com o pin do Core e a chave local, entrega só metadados."""
        c = self.paired()
        raw = {"session_id": "abc", "hook_event_name": "Notification", "notification_type": "permission_prompt",
               "cwd": "C:\\\\Users\\\\alguem\\\\projeto-secreto", "message": "rodar rm -rf?",
               "prompt": "segredo", "transcript_path": "C:\\\\x.jsonl"}
        env = {**os.environ, "JARVIS_LINK_DATA": self.tmp.name, "JARVIS_LINK_USB_PORT": str(self.usb_port)}
        subprocess.run([sys.executable, str(ROOT / "scripts" / "jarvis_dev_hook.py"), "claude"],
                       input=json.dumps(raw), text=True, env=env, timeout=10, check=True)
        st, snap = c.request("GET", "/api/v1/dev")
        self.assertEqual(st, 200)
        a = snap["agents"][0]
        self.assertEqual((a["tool"], a["project"], a["state"]), ("claude-code", "projeto-secreto", "waiting_permission"))
        dump = json.dumps(snap)
        for secret in ("segredo", "rm -rf", "x.jsonl", "alguem"):
            self.assertNotIn(secret, dump)

    def test_script_never_fails(self):
        env = {**os.environ, "JARVIS_LINK_DATA": self.tmp.name, "JARVIS_LINK_USB_PORT": "1"}
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "jarvis_dev_hook.py"), "claude"],
                           input="não é json", text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()

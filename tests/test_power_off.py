"""Desligar o PC: pedir, confirmar, cancelar. Nenhum teste chama o comando real.

    python -m unittest tests.test_power_off
"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import power_off  # noqa: E402
import tools  # noqa: E402
from link import actions  # noqa: E402
from power_off import PowerOff  # noqa: E402
from test_link import LinkTestBase  # noqa: E402


class PowerOffTest(unittest.TestCase):
    def setUp(self):
        self.ran = threading.Event()
        self.events: list[dict] = []
        self.p = PowerOff(self.events.append, run=self.ran.set, delay=0.15, ttl=5)

    def test_confirm_then_off(self):
        code = self.p.ask("a")["confirm"]
        self.assertFalse(self.ran.is_set())
        self.assertEqual(self.p.confirm("a", code)["state"], "countdown")
        self.assertTrue(self.ran.wait(3))
        self.assertEqual([e["state"] for e in self.events], ["countdown", "off"])
        self.assertIsNone(self.p.confirm("a", code))  # uso único

    def test_wrong_code_device_or_expired(self):
        code = self.p.ask("a")["confirm"]
        self.assertIsNone(self.p.confirm("b", code))
        self.assertIsNone(self.p.confirm("a", "errado"))
        self.assertIsNone(self.p.confirm("a", "çã"))
        self.p.ttl = 0
        self.assertIsNone(self.p.confirm("a", self.p.ask("a")["confirm"]))
        self.assertFalse(self.ran.wait(0.4))

    def test_cancel_countdown(self):
        self.p.confirm("a", self.p.ask("a")["confirm"])
        self.assertTrue(self.p.cancel())
        self.assertFalse(self.ran.wait(0.5))
        self.assertFalse(self.p.cancel())

    def test_failure_is_reported(self):
        self.p.run = mock.Mock(side_effect=RuntimeError("acesso negado"))
        self.p.confirm("a", self.p.ask("a")["confirm"])
        end = time.time() + 3
        while time.time() < end and self.events[-1]["state"] != "failed":
            time.sleep(0.02)
        self.assertEqual(self.events[-1], {"state": "failed", "message": "acesso negado"})

    def test_command_is_not_forced(self):
        ok = mock.Mock(returncode=0)
        with mock.patch.object(power_off.sys, "platform", "win32"), \
                mock.patch.dict(power_off.os.environ, {"JARVIS_POWER_DRY": "0"}), \
                mock.patch.object(power_off.subprocess, "run", return_value=ok) as run:
            power_off.shutdown_now()
        self.assertEqual(run.call_args.args[0][1:], ["/s", "/t", "0"])  # sem /f: não perde trabalho aberto


class RouteTest(LinkTestBase):
    def test_flow(self):
        ran = threading.Event()
        self.svc.power.run, self.svc.power.delay = ran.set, 0.1
        c = self.paired()
        self.assertEqual(c.request("POST", "/api/v1/power/off", {"op": "confirm"})[0], 409)
        self.assertEqual(c.request("POST", "/api/v1/power/off", {"op": "agora"})[0], 400)
        st, ask = c.request("POST", "/api/v1/power/off", {"op": "ask"})
        self.assertEqual((st, ask["state"]), (200, "ask"))
        other = self.paired("B")
        self.assertEqual(other.request("POST", "/api/v1/power/off", {"op": "confirm", "confirm": ask["confirm"]})[0], 409)
        self.assertFalse(ran.is_set())
        self.assertEqual(c.request("POST", "/api/v1/power/off", {"op": "confirm", "confirm": ask["confirm"]})[0], 200)
        self.assertTrue(ran.wait(4))

    def test_needs_actions_scope(self):
        c = self.paired("C", scopes=["assistant", "telemetry"])
        self.assertEqual(c.request("POST", "/api/v1/power/off", {"op": "ask"})[0], 403)


class DesktopToolTest(unittest.TestCase):
    def test_needs_confirmation_and_is_local_only(self):
        with mock.patch.object(power_off, "shutdown_now") as off, mock.patch.object(tools.threading, "Timer") as timer:
            for outcome in ("denied", "expired"):
                with mock.patch.object(tools.CONFIRMATIONS, "ask", return_value=outcome):
                    self.assertFalse(json.loads(tools.call_tool("shutdown_pc", {}))["ok"])
            timer.assert_not_called()
            with mock.patch.object(tools.CONFIRMATIONS, "ask", return_value="approved"):
                self.assertTrue(json.loads(tools.call_tool("shutdown_pc", {}))["ok"])
            timer.assert_called_once()
            with tools.tool_policy(actions.remote_tool_policy), mock.patch.object(tools.CONFIRMATIONS, "ask") as ask:
                self.assertFalse(json.loads(tools.call_tool("shutdown_pc", {}))["ok"])
                ask.assert_not_called()
            off.assert_not_called()

    def test_shortcut(self):
        from brain import Brain
        b = Brain.__new__(Brain)
        with mock.patch.object(Brain, "_exec_intent", side_effect=lambda name, *a: name):
            for t in ("desliga o computador", "Jarvis, desligar o PC.", "pode desligar meu computador pra mim"):
                self.assertEqual(b._intent_shortcut(t), "shutdown_pc", t)
            for t in ("não desliga o computador", "como desligar o computador da minha mãe", "desliga o som"):
                self.assertNotEqual(b._intent_shortcut(t), "shutdown_pc", t)


if __name__ == "__main__":
    unittest.main()

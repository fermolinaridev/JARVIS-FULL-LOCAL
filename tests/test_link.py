"""JARVIS Link: autenticação, pareamento, isolamento, idempotência, failover e adb.

    python -m unittest tests.test_link

Tudo roda em 127.0.0.1 com portas livres e uma pasta temporária. Nenhuma
ferramenta real é executada (tools.call_tool é trocado onde haveria efeito) e
o LLM é um cérebro falso: os dados destes testes são simulados.
"""
from __future__ import annotations

import http.client
import json
import queue
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tools  # noqa: E402
from link import actions, usb  # noqa: E402
from link.events import EventHub, Gap  # noqa: E402
from link.gpu import GpuSampler  # noqa: E402
from link.server import LinkService, _lan_client_allowed  # noqa: E402
from link.store import DeviceStore, Pairing  # noqa: E402
from link_client import (  # noqa: E402
    AUTH_REQUIRED, OFFLINE, WIFI_CONNECTED, LinkClient, NeedsUserConfirmation, TransportUnknown, Unreachable,
    new_request_id,
)
from memory import Memory  # noqa: E402


class FakeMemory:
    def __init__(self) -> None:
        self.history: list[dict] = []


class FakeBrain:
    def __init__(self, core: "FakeCore") -> None:
        self.core = core
        self.memory = FakeMemory()

    def think(self, text: str):
        self.core.calls.append(text)
        self.memory.history.append({"role": "user", "content": text})
        yield {"type": "assistant_start"}
        if text == "bloqueia":
            yield {"type": "token", "text": "pensando"}
            self.core.gate.wait(5)
            yield {"type": "token", "text": " ainda"}
        if text == "shell":
            yield {"type": "tool_call", "name": "execute_shell", "args": {"command": "echo x"}}
            result = tools.call_tool("execute_shell", {"command": "echo x"})
            yield {"type": "tool_result", "name": "execute_shell", "result": result}
            self.core.tool_results.append(result)
        answer = f"Resposta para {text}"
        for word in answer.split(" "):
            yield {"type": "token", "text": word + " "}
        self.memory.history.append({"role": "assistant", "content": answer})
        yield {"type": "assistant_end", "full_text": answer}


class FakeCore:
    model = "modelo-falso"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.tool_results: list[str] = []
        self.gate = threading.Event()

    def new_brain(self) -> FakeBrain:
        return FakeBrain(self)

    def turn(self):
        import contextlib
        return contextlib.nullcontext()

    def llm_health(self):
        return True, "ok"

    def stats(self):
        return {"system": {"cpu_percent": 12.5, "cpu_count": 12, "ram_used_gb": 8.0, "ram_total_gb": 16.0,
                           "ram_percent": 50.0, "disk_used_gb": 1.0, "disk_total_gb": 2.0, "disk_percent": 50.0,
                           "uptime": "1:00:00"},
                "net": {"rx_kbps": 1.0, "tx_kbps": 2.0}, "temps": {}, "processes": [{"pid": 1}], "ts": time.time()}

    def tts_status(self):
        return {"loaded": True, "device": "cpu", "error": None}

    def synthesize(self, text, language):
        return b"RIFF....WAVEfake"


class LinkTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.core = FakeCore()
        self.svc = LinkService(self.core, mode="lan", data_dir=Path(self.tmp.name), usb_port=0, lan_port=0,
                               lan_host="127.0.0.1", adb=False)
        with mock.patch("builtins.print"):
            self.svc.start()
        self.usb_port = self.svc.servers["usb"]["port"]
        self.lan_port = self.svc.servers["lan"]["port"]
        self.pin = self.svc.fingerprint

    def tearDown(self) -> None:
        self.core.gate.set()
        self.svc.stop()
        self.tmp.cleanup()

    def client(self, token: str | None = None, transports=None) -> LinkClient:
        return LinkClient(transports or [("usb", "127.0.0.1", self.usb_port), ("wifi", "127.0.0.1", self.lan_port)],
                          self.pin, token, timeout=5)

    def paired(self, name: str = "A20", scopes=None) -> LinkClient:
        code = self.svc.start_pairing(scopes)["code"]
        c = self.client()
        with mock.patch("builtins.print"):
            c.pair(code, name)
        return c

    def collect(self, c: LinkClient, until, last_event_id=None, timeout=4.0) -> list[dict]:
        """Lê eventos numa thread até `until(evs)` ou o prazo."""
        q: queue.Queue = queue.Queue()
        evs: list[dict] = []

        def run():
            try:
                for ev in c.events(last_event_id, timeout=timeout):
                    q.put(ev)
            except Exception as e:  # noqa: BLE001
                q.put(e)
            q.put(None)

        threading.Thread(target=run, daemon=True).start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                item = q.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None or isinstance(item, Exception):
                break
            evs.append(item)
            if until(evs):
                break
        return evs

    def raw(self, method, path, body=None, headers=None, port=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        conn = http.client.HTTPSConnection("127.0.0.1", port or self.usb_port, context=ctx, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data


class AuthAndPairingTest(LinkTestBase):
    def test_health_is_public_and_minimal(self):
        status, data = self.client().request("GET", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"ok", "service", "api", "core_id", "core_epoch", "time"})

    def test_everything_else_needs_token(self):
        c = self.client()
        for method, path in [("GET", "/api/v1/state"), ("GET", "/api/v1/capabilities"),
                             ("GET", "/api/v1/telemetry/system"), ("GET", "/api/v1/events")]:
            self.assertEqual(c.request(method, path)[0], 401, path)
        self.assertEqual(c.state, AUTH_REQUIRED)
        c.token = "inventado"
        self.assertEqual(c.request("GET", "/api/v1/state")[0], 401)

    def test_browser_requests_refused(self):
        status, _ = self.raw("GET", "/api/v1/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.raw("GET", "/api/v1/health", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)

    def test_pairing_flow_and_token_hashed_on_disk(self):
        c = self.paired()
        self.assertEqual(c.request("GET", "/api/v1/state")[0], 200)
        saved = (Path(self.tmp.name) / "devices.json").read_text(encoding="utf-8")
        self.assertNotIn(c.token, saved)
        self.assertIn("token_sha256", saved)

    def test_pairing_code_single_use(self):
        code = self.svc.start_pairing()["code"]
        with mock.patch("builtins.print"):
            self.client().pair(code, "um")
        with self.assertRaises(RuntimeError):
            self.client().pair(code, "dois")

    def test_wrong_codes_close_the_window(self):
        code = self.svc.start_pairing()["code"]
        wrong = f"{(int(code) + 1) % 10**8:08d}"
        for _ in range(5):
            with self.assertRaises(RuntimeError):
                self.client().pair(wrong, "x")
        with self.assertRaises(RuntimeError):
            self.client().pair(code, "x")  # o certo também morreu

    def test_pairing_expires(self):
        store = DeviceStore(Path(self.tmp.name) / "d2.json")
        p = Pairing(store, ttl=0.05)
        code = p.start()["code"]
        time.sleep(0.1)
        self.assertIsInstance(p.claim(code, "x"), str)

    def test_scopes_enforced(self):
        c = self.paired(scopes=["telemetry"])
        self.assertEqual(c.request("GET", "/api/v1/telemetry/system")[0], 200)
        status, data = c.request("POST", "/api/v1/assistant/message", {"request_id": new_request_id(), "text": "oi"})
        self.assertEqual(status, 403)
        self.assertEqual(data["error"]["code"], "forbidden_scope")

    def test_revoke_kills_token_and_stream(self):
        c = self.paired()
        done = threading.Event()

        def reader():
            list(c.events(timeout=10))
            done.set()

        threading.Thread(target=reader, daemon=True).start()
        time.sleep(0.3)
        dev_id = self.svc.store.list()[0]["id"]
        self.assertTrue(self.svc.revoke(dev_id))
        self.assertTrue(done.wait(3), "stream continuou aberto após revogar")
        self.assertEqual(c.request("GET", "/api/v1/state")[0], 401)

    def test_device_can_revoke_itself(self):
        c = self.paired()
        self.assertEqual(c.request("POST", "/api/v1/devices/revoke", {})[0], 200)
        self.assertEqual(c.request("GET", "/api/v1/state")[0], 401)

    def test_wrong_pin_never_sends_token(self):
        c = self.paired()
        c.pin = "0" * 64
        with self.assertRaises(Unreachable):
            c.request("GET", "/api/v1/state")

    def test_body_limits(self):
        c = self.paired()
        status, _ = self.raw("POST", "/api/v1/assistant/message", body=b"x" * 20000,
                             headers={"Authorization": f"Bearer {c.token}", "Content-Type": "application/json"})
        self.assertEqual(status, 413)
        status, _ = self.raw("POST", "/api/v1/assistant/message", body=b'{"text":"oi"}',
                             headers={"Authorization": f"Bearer {c.token}", "Content-Type": "text/plain"})
        self.assertEqual(status, 415)

    def test_lan_client_filter(self):
        for ip in ("192.168.0.5", "10.1.2.3", "172.16.0.1", "100.100.1.1", "127.0.0.1", "::ffff:192.168.1.2"):
            self.assertTrue(_lan_client_allowed(ip), ip)
        for ip in ("8.8.8.8", "200.1.2.3", "bad"):
            self.assertFalse(_lan_client_allowed(ip), ip)


class AssistantTest(LinkTestBase):
    def send(self, c, text, rid=None):
        return c.request("POST", "/api/v1/assistant/message", {"request_id": rid or new_request_id(), "text": text},
                         retry_safe=False)

    def wait_status(self, c, rid, final=("completed", "failed", "cancelled")):
        for _ in range(100):
            data = c.request("GET", f"/api/v1/assistant/status?request_id={rid}")[1]
            if data.get("status") in final:
                return data
            time.sleep(0.05)
        self.fail("turno não terminou")

    def test_events_are_isolated_per_device(self):
        a, b = self.paired("A"), self.paired("B")
        b_events: list[dict] = []
        t = threading.Thread(target=lambda: b_events.extend(self.collect(b, lambda e: False, timeout=1.5)))
        t.start()
        time.sleep(0.2)
        rid = new_request_id()
        a_events = []
        ta = threading.Thread(target=lambda: a_events.extend(
            self.collect(a, lambda e: any(x["type"] == "assistant.response.completed" for x in e))))
        ta.start()
        time.sleep(0.2)
        self.assertEqual(self.send(a, "segredo de A", rid)[0], 202)
        ta.join()
        t.join()
        types = [e["type"] for e in a_events]
        self.assertIn("assistant.thinking", types)
        self.assertIn("assistant.response.delta", types)
        done = [e for e in a_events if e["type"] == "assistant.response.completed"][0]
        self.assertEqual(done["payload"]["text"], "Resposta para segredo de A")
        self.assertEqual(done["request_id"], rid)
        self.assertEqual(b_events, [], "B recebeu evento de A")

    def test_conversations_are_separate(self):
        a, b = self.paired("A"), self.paired("B")
        self.wait_status(a, self.send(a, "um")[1]["request_id"])
        self.wait_status(b, self.send(b, "dois")[1]["request_id"])
        brains = self.svc.assistant._devices
        contents = [[m["content"] for m in da.brain.memory.history] for da in brains.values()]
        self.assertIn(["um", "Resposta para um"], contents)
        self.assertIn(["dois", "Resposta para dois"], contents)

    def test_duplicate_request_runs_once(self):
        c = self.paired()
        rid = new_request_id()
        self.assertEqual(self.send(c, "oi", rid)[0], 202)
        status, data = self.send(c, "oi", rid)
        self.assertEqual(status, 200)
        self.assertTrue(data["duplicate"])
        self.wait_status(c, rid)
        self.assertEqual(self.core.calls, ["oi"])
        self.assertEqual(self.send(c, "outro texto", rid)[0], 409)

    def test_one_turn_at_a_time_and_cancel(self):
        c = self.paired()
        rid = new_request_id()
        self.send(c, "bloqueia", rid)
        time.sleep(0.2)
        status, data = self.send(c, "enquanto isso")
        self.assertEqual((status, data["error"]["code"]), (409, "assistant_busy"))
        self.assertEqual(c.request("POST", "/api/v1/assistant/cancel", {"request_id": rid})[0], 200)
        self.core.gate.set()
        final = self.wait_status(c, rid)
        self.assertEqual(final["status"], "cancelled")
        history = list(self.svc.assistant._devices.values())[0].brain.memory.history
        self.assertEqual(history[-1]["content"], "[interrompido pelo usuário]")

    def test_remote_turn_cannot_use_shell(self):
        c = self.paired()
        with mock.patch("tools._run_shell") as run_shell:
            self.wait_status(c, self.send(c, "shell")[1]["request_id"])
        run_shell.assert_not_called()
        self.assertIn("não permitido", self.core.tool_results[0])

    def test_resume_and_gap(self):
        c = self.paired()
        rid = self.send(c, "primeiro")[1]["request_id"]
        self.wait_status(c, rid)
        dev_id = self.svc.store.list()[0]["id"]
        first_id = f"{self.svc.epoch}-1"
        evs = self.collect(c, lambda e: any(x["type"] == "assistant.response.completed" for x in e),
                           last_event_id=first_id)
        self.assertEqual(evs[0]["id"], f"{self.svc.epoch}-2")  # continua depois do 1, sem repetir
        evs = self.collect(c, lambda e: True, last_event_id="outraexecucao-3")
        self.assertEqual(evs[0]["type"], "sync.required")
        self.assertRaises(Gap, self.svc.hub.cursor_for, dev_id, "x-999999")

    def test_speech_and_telemetry(self):
        c = self.paired()
        status, wav = c.request("POST", "/api/v1/assistant/speech", {"text": "Às suas ordens"})
        self.assertEqual((status, wav[:4]), (200, b"RIFF"))
        self.svc._gpu = GpuSampler(exe="")  # sem NVIDIA
        status, t = c.request("GET", "/api/v1/telemetry/system")
        self.assertEqual(t["cpu"]["usage_percent"], 12.5)
        self.assertIsNone(t["gpu"])  # indisponível = null, nunca 0
        self.assertIn("gpu", t["unavailable"])
        self.assertNotIn("processes", t)
        self.assertIn("processes", c.request("GET", "/api/v1/telemetry/system?processes=1")[1])

    def test_telemetry_with_gpu(self):
        c = self.paired()
        self.svc._gpu = GpuSampler(exe="nvidia-smi", runner=lambda cmd: "RTX, 37, 4722, 8151, 47, [N/A], 30, 2565")
        self.svc._tele["data"] = None
        t = c.request("GET", "/api/v1/telemetry/system")[1]
        self.assertEqual(t["gpu"]["usage_percent"], 37)
        self.assertEqual(t["provider"], "psutil+nvidia-smi")
        self.assertIn("gpu.power_w", t["unavailable"])
        self.assertNotIn("gpu", t["unavailable"])


class ActionsTest(LinkTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.executed: list[tuple] = []
        patcher = mock.patch("tools.call_tool", side_effect=lambda n, a: (self.executed.append((n, a)) or '{"ok": true}'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_allowlisted_action(self):
        c = self.paired()
        data = c.execute_action("volume.set", {"percent": 30})
        self.assertEqual(data["status"], "completed")
        self.assertEqual(self.executed, [("volume_set", {"percent": 30})])

    def test_unknown_and_invalid(self):
        c = self.paired()
        c.refresh_state()
        base = {"core_epoch": c.core_epoch, "params": {}}
        s, d = c.request("POST", "/api/v1/actions/execute", {**base, "request_id": new_request_id(), "action": "shell.run"})
        self.assertEqual(s, 404)
        s, d = c.request("POST", "/api/v1/actions/execute",
                         {**base, "request_id": new_request_id(), "action": "volume.set", "params": {"percent": 300}})
        self.assertEqual(s, 400)
        s, d = c.request("POST", "/api/v1/actions/execute",
                         {**base, "request_id": new_request_id(), "action": "app.open", "params": {"name": "cmd"}})
        self.assertEqual(s, 400)
        s, d = c.request("POST", "/api/v1/actions/execute", {**base, "action": "media.next"})
        self.assertEqual(s, 400)  # sem request_id
        self.assertEqual(self.executed, [])

    def test_duplicate_runs_once(self):
        c = self.paired()
        rid = new_request_id()
        c.execute_action("media.next", request_id=rid)
        again = c.execute_action("media.next", request_id=rid)
        self.assertTrue(again["duplicate"])
        self.assertEqual(len(self.executed), 1)

    def test_stale_epoch_needs_user(self):
        c = self.paired()
        c.core_epoch = "antigo"
        with self.assertRaises(NeedsUserConfirmation):
            c.execute_action("media.next")
        self.assertEqual(self.executed, [])

    def test_unknown_result_is_recovered_not_repeated(self):
        c = self.paired()
        c.refresh_state()
        original = c.request
        cut = {"done": False}

        def flaky(method, path, payload=None, **kw):
            result = original(method, path, payload, **kw)
            if path == "/api/v1/actions/execute" and not cut["done"]:
                cut["done"] = True
                raise TransportUnknown("conexão caiu depois de enviar")
            return result

        c.request = flaky  # type: ignore[assignment]
        data = c.execute_action("media.play_pause")
        self.assertTrue(data["recovered"])
        self.assertEqual(data["status"], "completed")
        self.assertEqual(len(self.executed), 1)

    def test_remote_policy(self):
        pol = actions.remote_tool_policy
        for name, args in [("execute_shell", {"command": "dir"}), ("read_file", {"path": "x"}),
                           ("type_text", {"text": "x"}), ("clipboard_get", {}), ("open_url", {"url": "x"}),
                           ("open_app", {"name": "cmd"}), ("open_app", {"name": "powershell"}),
                           ("open_app", {"name": r"C:\x\y.exe"}), ("delete_note", {"note_id": "1"}),
                           ("save_playlist", {"name": "x"})]:
            self.assertIsNotNone(pol(name, args), name)
        for name, args in [("open_app", {"name": "Bloco de Notas"}), ("open_app", {"name": "WhatsApp"}), ("volume_up", {}), ("get_system_status", {})]:
            self.assertIsNone(pol(name, args), name)


class FailoverTest(LinkTestBase):
    def test_usb_then_wifi_then_offline(self):
        c = self.paired()
        self.assertEqual(c.request("GET", "/api/v1/state")[1]["transport"], "usb")
        usb_srv = self.svc.servers["usb"]["server"]
        usb_srv.shutdown()
        usb_srv.server_close()
        status, data = c.request("GET", "/api/v1/state")
        self.assertEqual((status, data["transport"], c.state), (200, "lan", WIFI_CONNECTED))
        lan_srv = self.svc.servers["lan"]["server"]
        lan_srv.shutdown()
        lan_srv.server_close()
        with self.assertRaises(Unreachable):
            c.request("GET", "/api/v1/state")
        self.assertEqual(c.state, OFFLINE)

    def test_new_stream_replaces_old(self):
        c = self.paired()
        first_done = threading.Event()

        def first():
            list(c.events(timeout=10))
            first_done.set()

        threading.Thread(target=first, daemon=True).start()
        time.sleep(0.3)
        c2 = LinkClient([("wifi", "127.0.0.1", self.lan_port)], self.pin, c.token)
        threading.Thread(target=lambda: list(c2.events(timeout=3)), daemon=True).start()
        self.assertTrue(first_done.wait(3), "o stream antigo deveria fechar no failover")


class HubTest(unittest.TestCase):
    def test_ring_overflow_is_gap(self):
        hub = EventHub("e1")
        for i in range(600):
            hub.publish("d", "x", {"i": i})
        self.assertRaises(Gap, hub.cursor_for, "d", "e1-10")
        self.assertEqual(hub.cursor_for("d", "e1-590"), 590)
        self.assertEqual(hub.cursor_for("d", None), 600)


class MemorySessionTest(unittest.TestCase):
    def test_session_shares_facts_not_history(self):
        with mock.patch.object(Memory, "_load"):
            m = Memory()
        s = m.session()
        s.add_message("user", "oi")
        self.assertEqual(m.history, [])
        self.assertIs(s.facts, m.facts)


class UsbTest(unittest.TestCase):
    def fake(self, outputs: dict[tuple, str], calls: list):
        def run(cmd, timeout=15):
            calls.append(cmd[1:])
            key = tuple(a for a in cmd[1:] if a not in ("-s", "SER"))
            out = outputs.get(key, "")
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return usb.Adb("adb", run=run)

    def test_parse_devices(self):
        text = ("List of devices attached\nR58TEST0001    device usb:1-1 product:a20ser model:SM_A205G device:a20\n"
                "emulator-5554  unauthorized\n")
        devs = usb.parse_devices(text)
        self.assertEqual(devs[0]["serial"], "R58TEST0001")
        self.assertEqual(devs[0]["model"], "SM_A205G")
        self.assertEqual(devs[1]["state"], "unauthorized")

    def test_choose_device(self):
        one = [{"serial": "A", "state": "device"}]
        two = one + [{"serial": "B", "state": "device"}]
        self.assertEqual(usb.choose_device(one, None)[0], "A")
        self.assertIsNone(usb.choose_device(two, None)[0])
        self.assertEqual(usb.choose_device(two, "B")[0], "B")
        self.assertIn("Permitir", usb.choose_device([{"serial": "A", "state": "unauthorized"}], None)[1])

    def test_reverse_created_ok_and_conflict(self):
        calls: list = []
        adb = self.fake({}, calls)
        self.assertEqual(usb.ensure_reverse(adb, "SER", 8775, 8775), "created")
        self.assertIn(["-s", "SER", "reverse", "--no-rebind", "tcp:8775", "tcp:8775"], calls)
        adb = self.fake({("reverse", "--list"): "UsbFfs tcp:8775 tcp:8775\n"}, [])
        self.assertEqual(usb.ensure_reverse(adb, "SER", 8775, 8775), "ok")
        calls = []
        adb = self.fake({("reverse", "--list"): "UsbFfs tcp:8775 tcp:51234\n"}, calls)
        self.assertEqual(usb.ensure_reverse(adb, "SER", 8775, 8775), "conflict:tcp:51234")
        self.assertFalse(any("--no-rebind" in c for c in calls), "não pode mexer na regra de outro programa")


if __name__ == "__main__":
    unittest.main()

"""Segurança da API local, do execute_shell e do open_app.

    python -m unittest tests.test_security

Nenhum comando real é executado: _run_shell, os.startfile e Popen são trocados.
"""
from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402
import tools  # noqa: E402
from confirmation import ConfirmationStore  # noqa: E402

JSON = {"Content-Type": "application/json"}


def wait_pending(store):
    for _ in range(500):
        if store.pending():
            return store.pending()[0]
        time.sleep(0.01)
    raise AssertionError("nenhuma confirmação pendente")


class ApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.own = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patcher = mock.patch.object(main, "process_turn")
        self.turn = patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read(), resp.headers

    def send(self, headers, body=b'{"text": "oi"}'):
        return self.request("POST", "/api/send_message", body, headers)[0]

    # --- chamadas do HUD continuam valendo ---

    def test_hud_calls_accepted(self):
        hud = {"Origin": self.own, "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.send({**hud, **JSON}), 200)
        for _ in range(100):
            if self.turn.called:
                break
            time.sleep(0.01)
        self.turn.assert_called_once_with("oi")
        self.assertEqual(self.request("POST", "/api/greet", None, hud)[0], 200)
        self.assertEqual(self.request("GET", "/api/tts/status", None, {"Sec-Fetch-Site": "same-origin"})[0], 200)

    def test_localhost_and_charset_accepted(self):
        host = f"localhost:{self.port}"
        self.assertEqual(self.send({"Host": host, "Origin": f"http://{host}",
                                    "Content-Type": "application/json; charset=utf-8"}), 200)

    def test_hud_page_cannot_be_framed(self):
        status, body, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"J.A.R.V.I.S", body)
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_tts_call_accepted(self):
        engine = mock.Mock()
        engine.synthesize.return_value = b"RIFFwav"
        with mock.patch.object(main, "tts_engine", engine):
            status, body, _ = self.request(
                "POST", "/api/tts", '{"text": "olá", "language": "pt"}'.encode(),
                {**JSON, "Origin": self.own})
        self.assertEqual((status, body), (200, b"RIFFwav"))
        engine.synthesize.assert_called_once_with("olá", language="pt")

    # --- recusas ---

    def test_foreign_host_rejected(self):
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1:1", "127.0.0.1", ""):
            with self.subTest(host=host):
                self.assertEqual(self.send({**JSON, "Host": host}), 403)
                self.assertEqual(self.request("GET", "/api/stats", None, {"Host": host})[0], 403)
        self.turn.assert_not_called()

    def test_foreign_origin_rejected(self):
        origins = ("https://evil.example", "null", "http://127.0.0.1:1",
                   f"https://127.0.0.1:{self.port}", f"http://127.0.0.1:{self.port}.evil.example")
        for origin in origins:
            with self.subTest(origin=origin):
                self.assertEqual(self.send({**JSON, "Origin": origin}), 403)
                self.assertEqual(self.request("POST", "/api/greet", None, {"Origin": origin})[0], 403)
                self.assertEqual(self.request("GET", "/api/events", None, {"Origin": origin})[0], 403)
        self.turn.assert_not_called()

    def test_cross_site_get_rejected(self):
        self.assertEqual(self.request("GET", "/api/stats", None, {"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_content_type_required(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None):
            with self.subTest(ctype=ctype):
                self.assertEqual(self.send({"Content-Type": ctype} if ctype else {}), 415)
        self.turn.assert_not_called()

    def test_body_limits(self):
        big = json.dumps({"text": "a" * main.MAX_BODY_BYTES}).encode()
        self.assertEqual(self.send(JSON, big), 413)
        for length in ("-1", "abc", "1e3"):
            with self.subTest(length=length):
                self.assertEqual(self.send({**JSON, "Content-Length": length}, b""), 400)
        self.assertEqual(self.send({**JSON, "Content-Length": "9" * 40}, b""), 413)
        self.turn.assert_not_called()

    def test_malformed_json_rejected(self):
        for body in (b"{", b"[]", b'"x"', b'{"text": 1}', b"[" * 50000):
            with self.subTest(body=body[:12]):
                self.assertEqual(self.send(JSON, body), 400)

    def test_confirm_unknown_id(self):
        status, _, _ = self.request("POST", "/api/confirm",
                                    b'{"id": "x", "command": "dir", "approve": true}', JSON)
        self.assertEqual(status, 409)

    def test_confirm_endpoint_releases_exact_command(self):
        with mock.patch.object(tools, "_run_shell", return_value={"exit_code": 0}) as shell:
            t = threading.Thread(target=tools.call_tool, args=("execute_shell", {"command": "dir"}))
            t.start()
            p = wait_pending(tools.CONFIRMATIONS)
            shell.assert_not_called()
            body = json.dumps({"id": p.id, "command": "dir", "approve": True}).encode()
            self.assertEqual(self.request("POST", "/api/confirm", body, {**JSON, "Origin": "http://evil"})[0], 403)
            self.assertEqual(self.request("POST", "/api/confirm", body, JSON)[0], 200)
            t.join(5)
            shell.assert_called_once_with("dir", 30, False)
            self.assertEqual(self.request("POST", "/api/confirm", body, JSON)[0], 409)


class ShellConfirmationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ConfirmationStore(ttl=5)
        self.events: list[dict] = []
        self.store.notify = self.events.append
        self.shell = mock.Mock(return_value={"exit_code": 0})
        for target, value in (("CONFIRMATIONS", self.store), ("_run_shell", self.shell)):
            patcher = mock.patch.object(tools, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, args):
        out: dict = {}
        t = threading.Thread(target=lambda: out.update(raw=tools.call_tool("execute_shell", args)))
        t.start()
        return t, out, wait_pending(self.store)

    def test_every_command_waits_even_without_keyword(self):
        for cmd in ("echo oi", "powershell -enc AAAA", "del x"):
            with self.subTest(cmd=cmd):
                t, out, p = self.start({"command": cmd})
                self.shell.assert_not_called()
                self.assertTrue(self.store.resolve(p.id, cmd, False))
                t.join(5)
                self.shell.assert_not_called()
                self.assertFalse(json.loads(out["raw"])["executed"])

    def test_approved_runs_once(self):
        t, _, p = self.start({"command": "echo oi", "timeout": 7})
        self.assertTrue(self.store.resolve(p.id, "echo oi", True))
        self.assertFalse(self.store.resolve(p.id, "echo oi", True))
        t.join(5)
        self.shell.assert_called_once_with("echo oi", 7, False)

    def test_bound_to_exact_command(self):
        t, _, p = self.start({"command": "echo oi"})
        self.assertFalse(self.store.resolve(p.id, "echo oi ", True))
        self.assertFalse(self.store.resolve("outro", "echo oi", True))
        self.store.resolve(p.id, "echo oi", False)
        t.join(5)
        self.shell.assert_not_called()

    def test_approval_does_not_carry_over(self):
        t, _, p = self.start({"command": "echo oi"})
        self.store.resolve(p.id, "echo oi", True)
        t.join(5)
        t, _, p2 = self.start({"command": "echo oi"})
        self.assertNotEqual(p.id, p2.id)
        self.assertFalse(self.store.resolve(p.id, "echo oi", True))
        self.store.resolve(p2.id, "echo oi", False)
        t.join(5)
        self.assertEqual(self.shell.call_count, 1)

    def test_expires(self):
        self.store.ttl = 0.2
        t, out, p = self.start({"command": "echo oi"})
        t.join(5)
        self.assertFalse(self.store.resolve(p.id, "echo oi", True))
        self.shell.assert_not_called()
        self.assertIn("prazo", out["raw"])
        self.assertEqual(self.events[-1]["outcome"], "expired")

    def test_llm_cannot_confirm(self):
        # argumentos inventados são descartados e o id não aparece no resultado
        t, out, p = self.start({"command": "echo oi", "confirm": True, "approved": True})
        self.shell.assert_not_called()
        # registro trocado: se o bloqueio falhar, o teste não digita de verdade
        fakes = {n: mock.Mock(return_value={}) for n in tools._KEYBOARD_TOOLS}
        with mock.patch.dict(tools.TOOL_REGISTRY, fakes):
            for name in fakes:
                self.assertIn("bloqueado", tools.call_tool(name, {}))
                fakes[name].assert_not_called()
        self.store.resolve(p.id, "echo oi", False)
        t.join(5)
        self.assertNotIn(p.id, out["raw"])
        self.assertFalse([n for n in tools.TOOL_REGISTRY if "confirm" in n])

    def test_invalid_command(self):
        for cmd in ("", "  ", None, ["dir"], "a" * (tools.MAX_COMMAND_CHARS + 1)):
            self.assertIn("error", tools.execute_shell(cmd))
        self.shell.assert_not_called()


class KeyboardConfirmationTest(unittest.TestCase):
    """Teclado simulado não pode servir de desvio para um terminal."""

    def setUp(self) -> None:
        self.gui = mock.Mock()
        self.store = mock.Mock()
        self.store.pending.return_value = []
        self.store.ask.return_value = "denied"
        self.restore = mock.Mock(return_value=True)
        for p in (mock.patch.dict(sys.modules, {"pyautogui": self.gui}),
                  mock.patch.object(tools, "CONFIRMATIONS", self.store),
                  mock.patch.object(tools, "_foreground_window", return_value=(42, "Windows PowerShell")),
                  mock.patch.object(tools, "_restore_foreground", self.restore)):
            p.start()
            self.addCleanup(p.stop)

    def assert_nothing_typed(self):
        self.gui.write.assert_not_called()
        self.gui.hotkey.assert_not_called()
        self.gui.press.assert_not_called()

    RISKY = (("type_text", {"text": "calc\n"}), ("press_key", {"key": "enter"}), ("press_key", {"key": "Return"}),
             ("press_key", {"key": "a"}), ("press_key", {"key": "f5"}), ("press_key", {"key": "win"}),
             ("hotkey", {"keys": ["win", "r"]}), ("hotkey", {"keys": "win+r"}),
             ("hotkey", {"keys": ["ctrl", "v"]}), ("hotkey", {"keys": ["shift", "insert"]}),
             ("hotkey", {"keys": ["enter"]}), ("hotkey", {"keys": ["tab", "enter"]}))

    def test_risky_keys_need_confirmation(self):
        for outcome in ("denied", "expired"):
            self.store.ask.return_value = outcome
            for name, args in self.RISKY:
                with self.subTest(name=name, args=args, outcome=outcome):
                    self.store.ask.reset_mock()
                    self.assertIn("NÃO executado", tools.call_tool(name, args))
                    self.store.ask.assert_called_once()
        self.assert_nothing_typed()

    def test_invalid_keys_rejected(self):
        for name, args in (("press_key", {"key": "\n"}), ("press_key", {"key": ["enter"]}),
                           ("hotkey", {"keys": []}), ("type_text", {"text": ["a"]}), ("type_text", {"text": ""})):
            with self.subTest(args=args):
                self.assertIn("error", json.loads(tools.call_tool(name, args)))
        self.assert_nothing_typed()

    def test_approved_shows_window_and_types_in_it(self):
        self.store.ask.return_value = "approved"
        self.assertTrue(tools.type_text("olá")["ok"])
        self.assertEqual(self.store.ask.call_args.args[0], "Janela: Windows PowerShell\nDigitar: olá")
        self.restore.assert_called_once_with(42)
        self.gui.write.assert_called_once()

    def test_not_typed_if_focus_is_lost(self):
        self.store.ask.return_value = "approved"
        self.restore.return_value = False
        for name, args in self.RISKY:
            self.assertIn("perdeu o foco", tools.call_tool(name, args))
        self.assert_nothing_typed()

    def test_harmless_keys_stay_free(self):
        self.assertTrue(tools.press_key("Space")["ok"])
        self.assertTrue(json.loads(tools.call_tool("hotkey", {"keys": ["ctrl", "c"]}))["ok"])
        self.store.ask.assert_not_called()


START_MENU = [("Visual Studio Code", "VSCode.ID"), ("Uninstall Foo Player", "bad"),
              ("Foo Player", "Foo.ID"), ("Câmera", "Cam.ID")]


class OpenAppTest(unittest.TestCase):
    def setUp(self) -> None:
        def which(name):
            return rf"C:\Windows\{name}.exe" if name in ("notepad", "calc") else None

        self.startfile, self.popen = mock.Mock(), mock.Mock()
        for p in (mock.patch.object(tools.platform, "system", return_value="Windows"),
                  mock.patch.object(tools, "_start_menu_apps", return_value=START_MENU),
                  mock.patch.object(tools, "_app_paths_lookup", return_value=None),
                  mock.patch.object(tools.shutil, "which", side_effect=which),
                  mock.patch.object(tools.os, "startfile", self.startfile, create=True),
                  mock.patch.object(tools.subprocess, "Popen", self.popen)):
            p.start()
            self.addCleanup(p.stop)

        front = mock.patch.object(tools, "_bring_to_front")  # não mexe nas janelas de quem roda os testes
        front.start()
        self.addCleanup(front.stop)

    def test_metacharacters_never_launch(self):
        payloads = ["notepad & calc", "notepad&calc", "x | calc", "x && calc", "x > C:\\a.txt", "%COMSPEC%",
                    "^&calc", '" & calc & "', "x\ncalc", r"\\evil\share\a.exe", "//evil/share/a.exe",
                    "file:///C:/Windows/System32/calc.exe", "ms-msdt:/id", "ms-settings:x & calc",
                    "shell:startup", r"..\a.exe", "cmd /c calc", "powershell -c calc", "", "a" * 300]
        for payload in payloads:
            with self.subTest(payload=payload):
                self.assertFalse(tools.open_app(payload)["ok"])
        self.startfile.assert_not_called()
        self.popen.assert_not_called()

    def assert_opens(self, name, target):
        self.startfile.reset_mock()
        self.assertTrue(tools.open_app(name)["ok"], name)
        self.startfile.assert_called_once_with(target)

    @unittest.skipUnless(sys.platform == "win32", "caminhos do Windows")
    def test_aliases_and_start_menu(self):
        self.assert_opens("Bloco de Notas", r"C:\Windows\notepad.exe")
        self.assert_opens("calculadora", r"C:\Windows\calc.exe")
        self.assert_opens("configuracoes", "ms-settings:")  # voz chega sem acento
        self.assert_opens("visual studio code", r"shell:AppsFolder\VSCode.ID")
        self.assert_opens("camera", r"shell:AppsFolder\Cam.ID")
        self.assert_opens("foo", r"shell:AppsFolder\Foo.ID")
        self.popen.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "caminhos do Windows")
    def test_explicit_path(self):
        with tempfile.TemporaryDirectory(prefix="a & b ") as d:
            for name, ok in (("app.exe", True), ("nota.txt", True), ("x.bat", False), ("x.ps1", False)):
                path = Path(d, name)
                path.write_bytes(b"")
                with self.subTest(name=name):
                    self.assertEqual(tools.open_app(str(path))["ok"], ok)
            self.assertFalse(tools.open_app(str(Path(d, "nao_existe.exe")))["ok"])
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Fase 8: Media Center — ponte GSMTC (com processo falso) e rotas.

    python -m unittest tests.test_media
"""
from __future__ import annotations

import io
import json
import sys
import threading
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link.media import MediaSessions, app_label  # noqa: E402
from test_link import LinkTestBase  # noqa: E402

STATE = {"ok": True, "sessions": ["SpotifyAB.SpotifyMusic_x!Spotify"], "session": {
    "app": "SpotifyAB.SpotifyMusic_x!Spotify", "title": "Faixa", "artist": "Artista", "album": "Álbum",
    "status": "Playing", "position_s": 12.0, "duration_s": 180.0, "updated": 1, "can": {"next": True}}}


class FakePs:
    """Imita o media_sessions.ps1: lê comandos e responde uma linha JSON."""

    def __init__(self, state=STATE, ready=True):
        self.r_out, self.w_out = io.StringIO(), None
        self.cmds = []
        self.state = state
        self.cover = {"ok": True, "data": None, "title": "Faixa", "artist": "Artista", "album": "Álbum"}
        self._lines = ['{"ready":true}' if ready else "erro"]
        self._ev = threading.Condition()
        self.stdin = self
        self.stdout = self
        self.dead = False

    # stdin
    def write(self, s):
        for cmd in s.strip().splitlines():
            self.cmds.append(cmd)
            with self._ev:
                self._lines.append(json.dumps(self.state if cmd == "get" else self.cover if cmd == "cover" else {"ok": True}))
                self._ev.notify()

    def flush(self):
        pass

    # stdout (iteração bloqueante)
    def __iter__(self):
        while not self.dead:
            with self._ev:
                while not self._lines and not self.dead:
                    self._ev.wait(0.05)
                if self._lines:
                    yield self._lines.pop(0) + "\n"

    def poll(self):
        return 1 if self.dead else None

    def kill(self):
        self.dead = True


class MediaSessionsTest(unittest.TestCase):
    def make(self, **kw):
        fake = FakePs(**kw)
        m = MediaSessions(spawn=lambda: fake)
        m.available = True
        return m, fake

    def test_state_and_control(self):
        m, fake = self.make()
        st = m.state()
        self.assertEqual(st["session"]["app"], "Spotify")
        self.assertEqual(st["session"]["status"], "playing")
        self.assertEqual(len(st["session"]["cover"]), 16)
        m.state()                                  # cache de 1 s
        self.assertEqual(fake.cmds.count("get"), 1)
        self.assertTrue(m.control("next")["ok"])
        self.assertIn("next", fake.cmds)
        with self.assertRaises(ValueError):
            m.control("rm")
        m.stop()

    def test_cover(self):
        m, fake = self.make()
        self.assertIsNone(m.cover()["data"])       # ainda não chegou: não fica em cache
        fake.cover["data"] = "iVBORw0KGgo="
        out = m.cover()
        self.assertEqual(out["id"], m.state()["session"]["cover"])
        self.assertTrue(out["data"].startswith("data:image/png;base64,"))
        fake.cover = {**fake.cover, "title": "Outra", "data": "PHNjcmlwdD4="}   # não é imagem
        self.assertIsNone(m.cover()["data"])

    def test_no_session_and_live_stream_without_duration(self):
        m, _ = self.make(state={"ok": True, "session": None, "sessions": []})
        self.assertIsNone(m.state()["session"])
        live = json.loads(json.dumps(STATE))
        live["session"]["duration_s"] = 0
        m2, _ = self.make(state=live)
        s = m2.state()["session"]
        self.assertIsNone(s["duration_s"])
        self.assertIsNone(s["position_s"])         # sem duração, posição não faz sentido

    def test_broken_bridge_is_reported(self):
        m, _ = self.make(ready=False)
        out = m.state()
        self.assertFalse(out["ok"])
        self.assertIn("indisponível", out["error"])

    def test_labels(self):
        self.assertEqual(app_label("Chrome"), "Chrome")
        self.assertEqual(app_label("308046B0AF4A39CB"), "308046B0AF4A39CB")
        self.assertIsNone(app_label(None))


class MediaRoutesTest(LinkTestBase):
    def test_routes(self):
        fake = FakePs()
        self.svc.media = MediaSessions(spawn=lambda: fake)
        self.svc.media.available = True
        c = self.paired()
        st, out = c.request("GET", "/api/v1/media")
        self.assertEqual((st, out["session"]["title"]), (200, "Faixa"))
        st, out = c.request("POST", "/api/v1/media/control", {"cmd": "toggle"})
        self.assertEqual((st, out["ok"]), (200, True))
        st, _ = c.request("POST", "/api/v1/media/control", {"cmd": "format c:"})
        self.assertEqual(st, 400)
        self.svc.media.pause(True)                  # modo jogo: vai pela tecla de mídia
        with mock.patch("link.actions.execute", return_value={"ok": True}) as run:
            st, out = c.request("POST", "/api/v1/media/control", {"cmd": "next"})
        self.assertEqual((st, out["ok"]), (200, True))
        run.assert_called_once_with("media.next", {})
        c2 = self.paired("B", scopes=["telemetry"])
        st, _ = c2.request("POST", "/api/v1/media/control", {"cmd": "toggle"})
        self.assertEqual(st, 403)


if __name__ == "__main__":
    unittest.main()

"""Fase 4: modos operacionais, clima, agenda e sincronização de notas pelo Link.

    python -m unittest tests.test_features

Core falso, Ollama falso e clima falso: nada sai da máquina.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link.modes import ModeManager  # noqa: E402
from link.weather import WeatherService  # noqa: E402
from link_client import new_request_id  # noqa: E402
from test_link import FakeCore, LinkTestBase  # noqa: E402


class ModeCore(FakeCore):
    """Simula o Ollama e o TTS: registra o que o modo pediu."""

    def __init__(self) -> None:
        super().__init__()
        self.loaded = {"modelo-falso", "outro-modelo-do-usuario"}
        self.tts_loaded = True
        self.effects: list[str] = []
        self.notes = FakeNotes()

    def llm_models(self):
        return [{"name": n} for n in sorted(self.loaded)]

    def llm_unload(self):
        self.effects.append("unload")
        self.loaded.discard(self.model)  # só o modelo do JARVIS
        return "unload"

    def llm_preload(self, keep_alive):
        self.effects.append("preload:" + keep_alive)
        self.loaded.add(self.model)
        return "carregado"

    def tts_unload(self):
        self.effects.append("tts_unload")
        was, self.tts_loaded = self.tts_loaded, False
        return was

    def tts_status(self):
        return {"loaded": self.tts_loaded, "device": "cpu", "error": None}

    def notes_store(self):
        return self.notes


class FakeNotes:
    def __init__(self) -> None:
        self.notes: list[dict] = []
        self.events = [{"id": "e1", "title": "Dentista", "when": "2099-01-01T10:00", "description": ""}]

    def import_note(self, text, origin_id, created_at, origin=""):
        for n in self.notes:
            if n["origin_id"] == origin_id:
                return n, False
        n = {"id": str(len(self.notes)), "text": text, "created_at": created_at, "origin_id": origin_id, "origin": origin}
        self.notes.append(n)
        return n, True

    def list_notes(self, limit=50):
        return self.notes[-limit:]

    def list_events(self, upcoming_only=False):
        return list(self.events)


class ModeManagerTest(unittest.TestCase):
    def test_gaming_unloads_only_jarvis_and_restores(self):
        core = ModeCore()
        changes = []
        mm = ModeManager(core, on_change=changes.append, log=lambda m: None)
        out = mm.set("gaming")
        self.assertEqual(out["previous"], "normal")
        self.assertIn("unload", core.effects)
        self.assertIn("tts_unload", core.effects)
        self.assertIn("outro-modelo-do-usuario", core.loaded)   # nunca toca em outros modelos
        self.assertFalse(out["state"]["real"]["llm_loaded"])
        self.assertFalse(out["state"]["real"]["tts_loaded"])
        self.assertFalse(mm.llm_allowed())
        self.assertFalse(mm.speech_allowed())
        mm.restore()
        self.assertEqual(mm.mode, "normal")
        self.assertTrue(mm.llm_allowed())
        self.assertEqual(len(changes), 2)

    def test_developer_preloads_in_background_and_reports_real_state(self):
        core = ModeCore()
        core.loaded.discard(core.model)
        changes = []
        with mock.patch.dict(os.environ, {"JARVIS_DEV_KEEP_ALIVE": "3h"}):
            ModeManager(core, on_change=changes.append, log=lambda m: None).set("developer")
        deadline = time.time() + 3
        while len(changes) < 2 and time.time() < deadline:
            time.sleep(0.02)
        self.assertIn("preload:3h", core.effects)
        self.assertTrue(changes[-1]["state"]["real"]["llm_loaded"])

    def test_persists_but_not_gaming(self):
        with tempfile.TemporaryDirectory() as d:
            ModeManager(ModeCore(), data_dir=Path(d), log=lambda m: None).set("research")
            self.assertEqual(ModeManager(ModeCore(), data_dir=Path(d), log=lambda m: None).mode, "research")
            ModeManager(ModeCore(), data_dir=Path(d), log=lambda m: None).set("gaming")
            self.assertEqual(ModeManager(ModeCore(), data_dir=Path(d), log=lambda m: None).mode, "research")

    def test_resume_reapplies_developer(self):
        with tempfile.TemporaryDirectory() as d:
            ModeManager(ModeCore(), data_dir=Path(d), log=lambda m: None).set("developer")
            core = ModeCore()
            mm = ModeManager(core, data_dir=Path(d), log=lambda m: None)
            mm.resume()
            deadline = time.time() + 3
            while not any(e.startswith("preload") for e in core.effects) and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(any(e.startswith("preload") for e in core.effects))

    def test_unknown_mode(self):
        with self.assertRaises(ValueError):
            ModeManager(ModeCore(), log=lambda m: None).set("turbo")

    def test_ollama_down_is_unknown_not_false(self):
        core = ModeCore()
        core.llm_models = lambda: None
        self.assertIsNone(ModeManager(core, log=lambda m: None).state()["real"]["llm_loaded"])


class WeatherTest(unittest.TestCase):
    RAW = {"current": {"temperature_2m": 24.3, "apparent_temperature": 25.0, "relative_humidity_2m": 70,
                       "weather_code": 3, "wind_speed_10m": 9.5, "is_day": 1},
           "daily": {"time": ["2026-12-18"], "temperature_2m_max": [29.0], "temperature_2m_min": [19.0],
                     "precipitation_probability_max": [40], "weather_code": [61]}}

    def test_not_configured(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = WeatherService(fetch=lambda u, p: self.fail("não deveria buscar")).get()
        self.assertFalse(out["configured"])

    def test_parses_and_caches(self):
        calls = []

        def fetch(url, params):
            calls.append(params)
            return self.RAW
        with mock.patch.dict(os.environ, {"JARVIS_WEATHER_LAT": "-23.5", "JARVIS_WEATHER_LON": "-46.6"}):
            w = WeatherService(fetch=fetch)
            a, b = w.get(), w.get()
        self.assertEqual(len(calls), 1)
        self.assertEqual(a["temperature_c"], 24.3)
        self.assertEqual(a["description"], "nublado")
        self.assertEqual(a["days"][0]["description"], "chuva fraca")
        self.assertIs(a, b)

    def test_failure_is_reported_not_invented(self):
        def boom(url, params):
            raise OSError("sem rede")
        with mock.patch.dict(os.environ, {"JARVIS_WEATHER_LAT": "1", "JARVIS_WEATHER_LON": "2"}):
            out = WeatherService(fetch=boom).get()
        self.assertFalse(out["ok"])
        self.assertNotIn("temperature_c", out)


class FeatureRoutesTest(LinkTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.core = ModeCore()
        self.svc.core = self.core
        self.svc.modes.core = self.core

    def test_mode_set_is_idempotent_and_blocks_llm_in_gaming(self):
        c = self.paired()
        _, before = c.request("GET", "/api/v1/state")
        rid = new_request_id()
        st, out = c.request("POST", "/api/v1/modes/set", {"request_id": rid, "mode": "gaming"})
        self.assertEqual((st, out["mode"]), (200, "gaming"))
        st, again = c.request("POST", "/api/v1/modes/set", {"request_id": rid, "mode": "gaming"})
        self.assertTrue(again["duplicate"])
        self.assertEqual(self.core.effects.count("unload"), 1)   # repetir não reaplica
        st, data = c.request("POST", "/api/v1/assistant/message", {"request_id": new_request_id(), "text": "oi"})
        self.assertEqual(st, 409)
        self.assertEqual(data["error"]["code"], "mode_blocks_llm")
        st, data = c.request("POST", "/api/v1/assistant/speech", {"text": "oi"})
        self.assertEqual(st, 409)
        st, state = c.request("GET", "/api/v1/state")
        self.assertEqual(state["mode"], "gaming")
        evs = self.collect(c, lambda e: any(x["type"] == "mode.changed" for x in e),
                           last_event_id=before["last_event_id"])
        self.assertTrue(any(x["type"] == "mode.changed" for x in evs))

    def test_mode_set_requires_actions_scope(self):
        c = self.paired(scopes=["assistant"])
        st, data = c.request("POST", "/api/v1/modes/set", {"request_id": new_request_id(), "mode": "gaming"})
        self.assertEqual(st, 403)
        st, data = c.request("GET", "/api/v1/modes")
        self.assertEqual(st, 200)

    def test_notes_sync_is_idempotent(self):
        c = self.paired()
        notes = [{"id": "n-aaaaaaaa", "text": "comprar leite", "ts": 1766000000000}]
        st, out = c.request("POST", "/api/v1/notes/sync", {"notes": notes})
        self.assertEqual((st, out["created"], out["accepted"]), (200, 1, ["n-aaaaaaaa"]))
        st, out = c.request("POST", "/api/v1/notes/sync", {"notes": notes})
        self.assertEqual(out["created"], 0)
        self.assertEqual(len(self.core.notes.notes), 1)
        st, agenda = c.request("GET", "/api/v1/agenda")
        self.assertEqual(agenda["events"][0]["title"], "Dentista")
        self.assertEqual(agenda["notes"][0]["text"], "comprar leite")

    def test_notes_sync_rejects_bad_input(self):
        c = self.paired()
        for bad in ([{"id": "x", "text": "a"}], [{"id": "n-aaaaaaaa", "text": ""}], "nada",
                    [{"id": "n-aaaaaaaa", "text": "a" * 3000}]):
            st, _ = c.request("POST", "/api/v1/notes/sync", {"notes": bad})
            self.assertEqual(st, 400, bad)
        self.assertEqual(self.core.notes.notes, [])

    def test_weather_route(self):
        c = self.paired()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JARVIS_WEATHER_LAT", None)
            st, out = c.request("GET", "/api/v1/weather")
        self.assertEqual(st, 200)
        self.assertFalse(out["configured"])


if __name__ == "__main__":
    unittest.main()

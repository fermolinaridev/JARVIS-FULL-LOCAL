"""Fase 10: registro de widgets, validação de layout, armazenamento e rotas.

    python -m unittest tests.test_layouts
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link import layouts  # noqa: E402
from link.layouts import LayoutError, LayoutStore, default_layout, validate  # noqa: E402
from link.server import _action_check  # noqa: E402
from test_link import LinkTestBase  # noqa: E402


class ValidateTest(unittest.TestCase):
    def test_default_and_templates_are_valid(self):
        validate(default_layout(), _action_check)
        for key in layouts.TEMPLATES:
            validate({"pages": [layouts._page_from_template(key)]}, _action_check)
        for spec in layouts.WIDGETS.values():
            for k in ("name", "category", "sizes", "source", "needs_pc", "refresh_ms", "cache", "config"):
                self.assertIn(k, spec)

    def test_rejects_unknown_and_bad_sizes(self):
        base = default_layout()
        bad = copy.deepcopy(base); bad["pages"][0]["widgets"].append({"type": "shell", "w": 2, "h": 1})
        with self.assertRaises(LayoutError):
            validate(bad, _action_check)
        bad = copy.deepcopy(base); bad["pages"][0]["widgets"][0] = {"type": "cpu", "w": 3, "h": 3}
        with self.assertRaises(LayoutError):
            validate(bad, _action_check)
        bad = copy.deepcopy(base); bad["pages"][0]["accent"] = "red; background:url(x)"
        with self.assertRaises(LayoutError):
            validate(bad, _action_check)
        bad = copy.deepcopy(base); bad["pages"][1]["id"] = bad["pages"][0]["id"]
        with self.assertRaises(LayoutError):
            validate(bad, _action_check)
        with self.assertRaises(LayoutError):
            validate({"pages": [{"id": f"p{i}", "name": "x", "widgets": []} for i in range(9)]}, _action_check)

    def test_actions_only_from_catalog(self):
        page = {"id": "a", "name": "Atalhos", "widgets": [
            {"type": "action", "w": 1, "h": 1, "config": {"action": "volume.up", "params": {"steps": 2}, "label": "Vol +"}}]}
        out = validate({"pages": [page]}, _action_check)
        self.assertEqual(out["pages"][0]["widgets"][0]["config"]["action"], "volume.up")
        for cfg in ({"action": "shell.run", "params": {"cmd": "del"}}, {"action": "volume.set", "params": {"percent": 900}},
                    {"action": "app.open", "params": {"name": "cmd"}}):
            p = copy.deepcopy(page); p["widgets"][0]["config"] = cfg
            with self.assertRaises(LayoutError):
                validate({"pages": [p]}, _action_check)

    def test_strips_markup_and_unknown_fields(self):
        out = validate({"pages": [{"id": "x", "name": "<b>Meu</b> painel", "evil": 1, "widgets": [
            {"type": "clock", "w": 4, "h": 2, "config": {"seconds": 1, "onload": "x"}}]}],
            "night": {"start": "23:30", "end": "06:00", "off_min": 5}, "game": {"hidden": ["latency_ms", "rm -rf"]}},
            _action_check)
        self.assertEqual(out["pages"][0]["name"], "bMeu/b painel")
        self.assertNotIn("evil", out["pages"][0])
        self.assertEqual(out["pages"][0]["widgets"][0]["config"], {"seconds": True})
        self.assertEqual(out["game"]["hidden"], ["latency_ms"])
        with self.assertRaises(LayoutError):
            validate({"pages": out["pages"], "night": {"start": "25:00"}}, _action_check)


class StoreTest(unittest.TestCase):
    def test_save_revision_reload_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            got = []
            st = LayoutStore(Path(d), _action_check, on_change=got.append)
            self.assertEqual(st.get()["revision"], 0)
            lay = st.get(); lay["pages"][0]["name"] = "Casa"
            saved = st.save(lay)
            self.assertEqual((saved["revision"], got[-1]["revision"]), (1, 1))
            self.assertEqual(LayoutStore(Path(d), _action_check).get()["pages"][0]["name"], "Casa")
            with self.assertRaises(LayoutError):
                st.save({"pages": []})
            self.assertEqual(st.get()["revision"], 1)          # inválido não substitui o último válido
            (Path(d) / "layout.json").write_text("{quebrado", encoding="utf-8")
            self.assertEqual(LayoutStore(Path(d), _action_check).get()["revision"], 0)
            self.assertEqual(st.reset()["revision"], 2)


class LayoutRoutesTest(LinkTestBase):
    def test_device_reads_and_gets_event(self):
        c = self.paired()
        st, lay = c.request("GET", "/api/v1/layout")
        self.assertEqual(st, 200)
        st, reg = c.request("GET", "/api/v1/widgets")
        self.assertIn("fps", reg["widgets"])
        st, state = c.request("GET", "/api/v1/state")
        lay["pages"][0]["name"] = "Mesa"
        self.svc.layouts.save(lay)
        evs = self.collect(c, lambda e: any(x["type"] == "layout.changed" for x in e),
                           last_event_id=state["last_event_id"])
        self.assertTrue(any(x["type"] == "layout.changed" for x in evs))
        st, _ = c.request("POST", "/api/v1/layout", {"layout": lay})   # aparelho não edita
        self.assertIn(st, (404, 405))


if __name__ == "__main__":
    unittest.main()

"""Fase 5: System Monitor detalhado (psutil + LibreHardwareMonitor opcional).

    python -m unittest tests.test_sysmon

O data.json abaixo é um recorte sintético no formato do LibreHardwareMonitor.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link.gpu import GpuSampler  # noqa: E402
from link.sysmon import SystemSampler, lhm_credentials, parse_lhm  # noqa: E402
from test_features import ModeCore  # noqa: E402
from test_link import LinkTestBase  # noqa: E402

LHM = {"Text": "Sensor", "Children": [{"Text": "PC", "Children": [
    {"Text": "12th Gen Intel Core i5-12400F", "ImageURL": "images_icon/cpu.png", "Children": [
        {"Text": "Clocks", "Children": [
            {"Text": "Bus Speed", "Value": "100,0 MHz", "Type": "Clock", "SensorId": "/intelcpu/0/clock/0"},
            {"Text": "P-Core #1", "Value": "4000,0 MHz", "Type": "Clock", "SensorId": "/intelcpu/0/clock/1"},
            {"Text": "CPU Core #2", "Value": "4200,0 MHz", "Type": "Clock", "SensorId": "/intelcpu/0/clock/2"}]},
        {"Text": "Temperatures", "Children": [
            {"Text": "Core Max", "Value": "70,0 °C", "Type": "Temperature", "SensorId": "/intelcpu/0/temperature/7"},
            {"Text": "CPU Package", "Value": "68,5 °C", "Type": "Temperature", "SensorId": "/intelcpu/0/temperature/6"}]},
        {"Text": "Powers", "Children": [
            {"Text": "CPU Package", "Value": "45,2 W", "Type": "Power", "SensorId": "/intelcpu/0/power/0"}]}]},
    {"Text": "NVIDIA GeForce RTX 5060", "ImageURL": "images_icon/nvidia.png", "Children": [
        {"Text": "Temperatures", "Children": [
            {"Text": "GPU Core", "Value": "55,0 °C", "Type": "Temperature", "SensorId": "/gpu-nvidia/0/temperature/0"}]}]},
    {"Text": "Samsung SSD 980 1TB", "ImageURL": "images_icon/nvme.png", "Children": [
        {"Text": "Temperatures", "Children": [
            {"Text": "Composite Temperature", "Value": "41,0 °C", "Type": "Temperature", "SensorId": "/nvme/0/temperature/0"}]}]},
]}]}


class ParseLhmTest(unittest.TestCase):
    def test_extracts_only_unambiguous_sensors(self):
        out = parse_lhm(LHM)
        self.assertEqual(out["cpu_temperature_c"], 68.5)   # Package, não "Core Max"
        self.assertEqual(out["cpu_power_w"], 45.2)
        self.assertEqual(out["cpu_clock_mhz"], 4100)       # média dos núcleos, sem o barramento
        self.assertEqual(out["disk_temperatures"], {"Samsung SSD 980 1TB": 41.0})

    def test_empty_tree_is_all_null(self):
        out = parse_lhm({"Text": "Sensor", "Children": []})
        self.assertEqual(out, {"cpu_temperature_c": None, "cpu_power_w": None, "cpu_clock_mhz": None,
                               "disk_temperatures": None})


class LhmCredentialsTest(unittest.TestCase):
    def test_reads_only_when_enabled(self):
        tpl = ('<configuration><appSettings><add key="authenticationEnabled" value="{}" />'
               '<add key="authenticationUserName" value="jarvis" />'
               '<add key="authenticationPassword" value="abc" /></appSettings></configuration>')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.config"
            self.assertIsNone(lhm_credentials(p))
            p.write_text(tpl.format("false"), encoding="utf-8")
            self.assertIsNone(lhm_credentials(p))
            p.write_text(tpl.format("true"), encoding="utf-8")
            self.assertEqual(lhm_credentials(p), ("jarvis", "abc"))


class LhmUrlTest(unittest.TestCase):
    def test_only_localhost_http(self):
        for url, ok in (("http://127.0.0.1:8085/data.json", True), ("http://localhost:8085/data.json", True),
                        ("http://192.168.0.2:8085/data.json", False), ("https://127.0.0.1/data.json", False),
                        ("", False)):
            with mock.patch.dict(os.environ, {"JARVIS_LHM_URL": url}):
                self.assertEqual(SystemSampler.lhm_url() is not None, ok, url)

    def test_sample_uses_lhm_and_backs_off_on_failure(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return LHM
        with mock.patch.dict(os.environ, {"JARVIS_LHM_URL": "http://127.0.0.1:8085/data.json"}):
            d = SystemSampler(fetch=fetch).sample()
            self.assertEqual(d["cpu"]["temperature_c"], 68.5)
            self.assertEqual(d["sensors_provider"], "librehardwaremonitor")

            def boom(url):
                calls.append("boom")
                raise OSError("LHM fechado")
            s = SystemSampler(fetch=boom)
            self.assertIsNone(s.sample()["cpu"]["temperature_c"])
            s._t = 0  # força nova coleta: dentro dos 30 s de espera não tenta de novo
            s.sample()
            self.assertEqual(calls.count("boom"), 1)

    def test_without_lhm_sensors_are_null_not_zero(self):
        with mock.patch.dict(os.environ, {"JARVIS_LHM_URL": ""}):
            d = SystemSampler(fetch=lambda u: self.fail("não deveria buscar")).sample()
        self.assertIsNone(d["cpu"]["temperature_c"])
        self.assertIsNone(d["cpu"]["power_w"])
        self.assertTrue(d["ram"]["total_gb"] > 0)
        self.assertTrue(len(d["cpu"]["per_core_percent"]) >= 1)


class DetailRouteTest(LinkTestBase):
    def test_detail_adds_monitor_and_ai_fields(self):
        core = ModeCore()
        self.svc.core = core
        self.svc.modes.core = core
        self.svc._gpu = GpuSampler(exe="")
        c = self.paired()
        st, t = c.request("GET", "/api/v1/telemetry/system?detail=1&processes=1")
        self.assertEqual(st, 200)
        self.assertIn("per_core_percent", t["cpu"])
        self.assertIn("available_gb", t["ram"])
        self.assertIsInstance(t["disks"], list)
        self.assertIn("by_ram", t["processes"])
        self.assertTrue(t["ai"]["model_loaded"])
        self.assertEqual(t["ai"]["other_models_loaded"], ["outro-modelo-do-usuario"])
        self.assertEqual(t["ai"]["mode"], "normal")
        self.assertIn("cpu.power_w", t["unavailable"])
        st, plain = c.request("GET", "/api/v1/telemetry/system")
        self.assertNotIn("ai", plain)   # o resumo continua leve


if __name__ == "__main__":
    unittest.main()


class WinProcessTableTest(unittest.TestCase):
    """Consulta nativa de processos (Windows x64): mesmo resultado do psutil, numa chamada só."""

    def test_matches_psutil_for_this_process(self):
        import os
        import psutil
        from link.sysmon import win_process_table
        table = win_process_table()
        if table is None:
            self.skipTest("só Windows x64")
        me = [r for r in table if r[0] == os.getpid()]
        self.assertEqual(len(me), 1)
        pid, name, ws, cpu_s = me[0]
        p = psutil.Process(pid)
        self.assertEqual(name.lower(), p.name().lower())
        self.assertLess(abs(ws - p.memory_info().rss), 16 << 20)
        self.assertGreaterEqual(cpu_s, 0.0)
        self.assertGreater(len(table), 20)

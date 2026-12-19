"""Fase 6: Game Mode — estatística de quadros, CSV do PresentMon, detecção e rotas.

    python -m unittest tests.test_game

Quadros e processos simulados: nenhum jogo nem PresentMon de verdade.
"""
from __future__ import annotations

import io
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from link.game import CsvFrames, FrameStats, GameLibrary, GameManager, PresentMonProvider, game_telemetry  # noqa: E402
from link.modes import ModeManager  # noqa: E402
from test_features import ModeCore  # noqa: E402
from test_link import LinkTestBase  # noqa: E402


class FrameStatsTest(unittest.TestCase):
    def test_steady_60fps(self):
        st = FrameStats()
        t = 100.0
        for _ in range(600):            # 10 s a 60 FPS
            t += 1 / 60
            st.add(1000 / 60, True, False, now=t)
        s = st.snapshot(now=t)
        self.assertIn(s["fps_current"], (59, 60, 61))
        self.assertAlmostEqual(s["fps_average"], 60, delta=1)
        self.assertAlmostEqual(s["fps_1_percent_low"], 60, delta=1)
        self.assertIsNone(s["fps_0_1_percent_low"])   # menos de 1000 quadros
        self.assertAlmostEqual(s["frame_time_ms"], 16.67, delta=0.1)
        self.assertTrue(s["frame_time_graph_ms"])

    def test_stutter_shows_in_lows(self):
        st = FrameStats()
        t = 0.0
        for i in range(2000):
            ft = 50.0 if i % 100 == 0 else 10.0   # 1% dos quadros com 50 ms
            t += ft / 1000
            st.add(ft, True, False, now=t)
        s = st.snapshot(now=t)
        self.assertGreater(s["fps_average"], 90)
        self.assertLess(s["fps_1_percent_low"], 30)
        self.assertIsNotNone(s["fps_0_1_percent_low"])

    def test_generated_frames_are_not_rendered(self):
        st = FrameStats()
        t = 0.0
        for _ in range(240):            # 60 renderizados + 60 gerados por segundo
            t += 1 / 120
            st.add(8.33, True, False, now=t)
            st.add(8.33, True, True, now=t)
        s = st.snapshot(now=t)
        self.assertLess(s["rendered_fps"], s["displayed_fps"])
        self.assertTrue(s["generated_frames_present"])

    def test_empty_is_null_not_zero(self):
        s = FrameStats().snapshot()
        for k in ("fps_current", "fps_average", "fps_1_percent_low", "frame_time_ms", "displayed_fps"):
            self.assertIsNone(s[k], k)

    def test_ignores_absurd_frames_and_bounds_memory(self):
        st = FrameStats()
        st.add(None, True, False)
        st.add(-1, True, False)
        st.add(99999, True, False)
        self.assertEqual(st.snapshot()["frames_in_window"], 0)
        for i in range(FrameStats.MAX_FRAMES + 50):
            st.add(5.0, True, False, now=float(i) / 1000)
        self.assertEqual(len(st._frames), FrameStats.MAX_FRAMES)


class CsvTest(unittest.TestCase):
    def test_current_format(self):
        hdr = ["Application", "ProcessID", "SwapChainAddress", "PresentRuntime", "FrameType", "CPUStartTime",
               "MsCPUBusy", "MsCPUWait", "MsGPUTime", "DisplayLatency", "DisplayedTime", "MsPCLatency"]
        c = CsvFrames(hdr)
        row = ["game.exe", "42", "0x1", "DXGI", "Application", "1.0", "10.0", "6.5", "9.0", "20.0", "16.6", "NA"]
        ft, disp, gen, lat, app, pid = c.frame(row)
        self.assertEqual((ft, disp, gen, lat, app, pid), (16.5, True, False, 20.0, "game.exe", 42))
        row[4], row[10] = "NVIDIA_DLSS_FG", "NA"
        ft, disp, gen, *_ = c.frame(row)
        self.assertTrue(gen)
        self.assertFalse(disp)

    def test_v1_format(self):
        hdr = ["Application", "ProcessID", "SwapChainAddress", "Runtime", "SyncInterval", "PresentFlags", "Dropped",
               "TimeInSeconds", "MsBetweenPresents", "MsBetweenDisplayChange", "MsInPresentAPI", "MsUntilDisplayed"]
        c = CsvFrames(hdr)
        ft, disp, gen, lat, _, _ = c.frame(["g.exe", "7", "0x1", "DXGI", "1", "0", "0", "1.0", "8.0", "8.1", "0.1", "12.0"])
        self.assertEqual((ft, disp, gen, lat), (8.0, True, False, 12.0))
        _, disp, *_ = c.frame(["g.exe", "7", "0x1", "DXGI", "1", "0", "1", "1.0", "8.0", "0", "0.1", "12.0"])
        self.assertFalse(disp)

    def test_provider_reads_stream(self):
        csv_text = ("Application,ProcessID,FrameType,MsBetweenPresents,DisplayedTime\n" +
                    "".join("game.exe,42,Application,10.0,10.0\n" for _ in range(300)))

        class FakeProc:
            def __init__(self):
                self.stdout = io.StringIO(csv_text)
                self.stderr = io.StringIO("")

            def poll(self):
                return None

            def terminate(self):
                pass

        p = PresentMonProvider(exe="PresentMon.exe", popen=lambda *a, **k: FakeProc())
        self.assertTrue(p.start("game.exe", 42))
        deadline = time.time() + 2
        while p.stats.snapshot()["frames_in_window"] < 300 and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(p.stats.snapshot()["frames_in_window"], 300)

    def test_provider_reads_real_presentmon_encodings(self):
        # A 2.6.1 real escreve UTF-16 LE com BOM no stdout redirecionado.
        text = "Application,ProcessID,MsBetweenPresents,MsBetweenDisplayChange\r\n" + "g.exe,42,10.0,10.0\r\n" * 50
        for enc in ("utf-16", "utf-8"):
            proc = mock.Mock(stdout=io.BufferedReader(io.BytesIO(text.encode(enc))))
            proc.poll.return_value = None
            p = PresentMonProvider(exe="PresentMon.exe")
            p._read(proc, p.stats)
            self.assertEqual(p.stats.snapshot()["frames_in_window"], 50, enc)

    def test_buffered_frames_use_their_own_timestamps(self):
        # 3 s a 15 FPS entregues de uma vez: o FPS é 15, não 45.
        rows = "".join(f"g.exe,42,{i * 66.667:.3f},66.667,66.667\r\n" for i in range(45))
        text = "Application,ProcessID,TimeInMs,MsBetweenPresents,MsBetweenDisplayChange\r\n" + rows
        proc = mock.Mock(stdout=io.BufferedReader(io.BytesIO(text.encode("utf-16"))))
        proc.poll.return_value = None
        p = PresentMonProvider(exe="PresentMon.exe")
        p._read(proc, p.stats)
        s = p.stats.snapshot()
        self.assertIn(s["fps_current"], (15, 16))
        self.assertAlmostEqual(s["fps_average"], 15, delta=0.5)
        self.assertIsNone(p.stats.snapshot(now=time.monotonic() + 10)["fps_current"])

    def test_utf16_access_denied_is_explained(self):
        proc = mock.Mock(stdout=io.BufferedReader(io.BytesIO(b"")),
                         stderr=io.BufferedReader(io.BytesIO("error: access denied".encode("utf-16"))))
        proc.poll.return_value = 6
        p = PresentMonProvider(exe="PresentMon.exe")
        p.proc = proc
        p._read(proc, p.stats)
        self.assertIn("permissão", p.error)

    def test_missing_presentmon_is_reported(self):
        p = PresentMonProvider(exe="")
        self.assertFalse(p.start("game.exe"))
        self.assertFalse(p.capabilities()["available"])
        self.assertIn("não", p.error)


class FakeProvider(PresentMonProvider):
    def __init__(self):
        super().__init__(exe="x")
        self.started = []

    def start(self, process_name, pid=None):
        self.started.append((process_name, pid))
        self.proc = type("P", (), {"poll": lambda s: None, "terminate": lambda s: None})()
        return True


class GameManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.core = ModeCore()
        self.modes = ModeManager(self.core, log=lambda m: None)
        self.events = []
        self.fg = None
        self.alive = {1234: True}
        self.gm = GameManager(self.modes, publish=lambda t, p: self.events.append((t, p)), data_dir=Path(self.tmp.name),
                              provider=FakeProvider(), foreground=lambda: self.fg,
                              alive=lambda pid: self.alive.get(pid, False), log=lambda m: None)
        self.gm.detect, self.gm.auto_mode = True, True

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_flow(self):
        self.modes.set("developer")
        self.fg = (1234, "cs2.exe")
        self.gm.tick()
        self.assertEqual(self.modes.mode, "gaming")
        self.assertEqual(self.gm.provider.started, [("cs2.exe", 1234)])
        self.assertEqual(self.events[-1][0], "game.started")
        self.assertEqual(self.events[-1][1]["game_name"], "Counter-Strike 2")
        self.fg = (999, "explorer.exe")      # alt-tab: não encerra
        self.gm.tick()
        self.assertIsNotNone(self.gm.current)
        self.alive[1234] = False              # jogo fechou
        self.gm.tick()
        self.assertIsNone(self.gm.current)
        self.assertEqual(self.modes.mode, "developer")   # restaura o modo anterior
        self.assertEqual(self.events[-1][0], "game.ended")

    def test_gpu_heavy_apps_are_not_games(self):
        for exe in ("blender.exe", "python.exe", "ollama.exe", "chrome.exe", "unknown.exe"):
            self.fg = (1234, exe)
            self.gm.tick()
            self.assertIsNone(self.gm.current, exe)
        self.assertEqual(self.modes.mode, "normal")

    def test_custom_library_and_ignore(self):
        lib = self.gm.library
        lib.add("MeuJogo.exe", "Meu Jogo")
        lib.remove("cs2.exe")
        again = GameLibrary(Path(self.tmp.name) / "games.json")
        self.assertEqual(again.match("meujogo.exe"), "Meu Jogo")
        self.assertIsNone(again.match("cs2.exe"))
        with self.assertRaises(ValueError):
            lib.add("..\\evil.exe")

    def test_detection_off_and_no_auto_mode(self):
        self.gm.detect = False
        self.fg = (1234, "cs2.exe")
        self.gm.tick()
        self.assertIsNone(self.gm.current)
        self.gm.detect, self.gm.auto_mode = True, False
        self.gm.tick()
        self.assertIsNotNone(self.gm.current)
        self.assertEqual(self.modes.mode, "normal")

    def test_standard_telemetry_nulls(self):
        t = game_telemetry(self.gm, None, {"cpu": {"usage_percent": 10}, "ram": {"used_gb": 8.0, "total_gb": 16.0}})
        self.assertIsNone(t["game_name"])
        self.assertIsNone(t["fps_current"])
        self.assertIsNone(t["gpu_temperature_c"])
        self.assertEqual(t["ram_total_mb"], 16000)
        self.assertIn("cpu_usage_percent", t["available_metrics"])
        self.assertNotIn("fps_current", t["available_metrics"])


class GameRoutesTest(LinkTestBase):
    def test_routes(self):
        self.svc.game.detect = False
        c = self.paired()
        sysd = {"cpu": {"temperature_c": 51.0}, "ram": {}, "disks": [], "disk_io": {}}
        with mock.patch("link.sysmon.SystemSampler.sample", return_value=sysd):
            st, t = c.request("GET", "/api/v1/telemetry/game")
        self.assertEqual(st, 200)
        self.assertIsNone(t["fps_current"])
        self.assertEqual(t["cpu_temperature_c"], 51.0)
        st, s = c.request("GET", "/api/v1/game/status")
        self.assertTrue(any(g["exe"] == "cs2.exe" for g in s["library"]))
        st, s = c.request("POST", "/api/v1/game/control", {"op": "add", "exe": "novo.exe", "name": "Novo"})
        self.assertEqual(st, 200)
        st, _ = c.request("POST", "/api/v1/game/control", {"op": "add", "exe": "c:/x.exe"})
        self.assertEqual(st, 400)
        st, _ = c.request("POST", "/api/v1/game/control", {"op": "rm -rf"})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()

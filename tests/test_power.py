"""Fase 9: dados de Wake-on-LAN do Core (placa de rede e diagnóstico do Windows).

    python -m unittest tests.test_power
"""
from __future__ import annotations

import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import psutil  # noqa: E402

from link import power  # noqa: E402
from test_link import LinkTestBase  # noqa: E402


def nic(mac, ip, mask="255.255.255.0"):
    return [NS(family=psutil.AF_LINK, address=mac, netmask=None),
            NS(family=socket.AF_INET, address=ip, netmask=mask)]


class LanInterfaceTest(unittest.TestCase):
    def test_prefers_wired_private(self):
        addrs = {
            "Wi-Fi": nic("AA-BB-CC-DD-EE-01", "192.168.15.80"),
            "Ethernet": nic("00-E0-07-00-00-01", "192.168.15.57"),
            "vEthernet (WSL)": nic("00-15-5D-00-00-01", "172.20.0.1"),
            "Conexão de Rede Bluetooth": nic("90-DE-80-00-00-01", "169.254.1.2"),
        }
        stats = {k: NS(isup=True, speed=1000) for k in addrs}
        out = power.lan_interface(addrs, stats)
        self.assertEqual((out["interface"], out["mac"], out["broadcast"], out["wired"]),
                         ("Ethernet", "00:E0:07:00:00:01", "192.168.15.255", True))

    def test_skips_down_public_and_bad_mac(self):
        addrs = {"Ethernet": nic("00-E0-07-00-00-01", "192.168.15.57"),
                 "Ethernet 2": nic("00-00-00-00-00-00", "10.0.0.5"),
                 "Ethernet 3": nic("00-E0-07-00-00-03", "8.8.8.8")}
        stats = {"Ethernet": NS(isup=False, speed=0), "Ethernet 2": NS(isup=True, speed=0), "Ethernet 3": NS(isup=True, speed=0)}
        self.assertIsNone(power.lan_interface(addrs, stats))

    def test_mac(self):
        self.assertEqual(power.normalize_mac("00-e0-07-bf-40-67"), "00:E0:07:BF:40:67")
        self.assertIsNone(power.normalize_mac("FF:FF:FF:FF:FF:FF"))
        self.assertIsNone(power.normalize_mac("00:E0:07"))


class WindowsCheckTest(unittest.TestCase):
    def setUp(self):
        power._CACHE.update(t=0.0, v=None)

    def run_check(self, armed, prog, reg):
        answers = {"wake_armed": armed, "wake_programmable": prog}

        def runner(args):
            if args[0] == "reg":
                return (0, reg) if reg is not None else (1, "")
            return 0, answers[args[-1]]
        if sys.platform != "win32":
            self.skipTest("só Windows")
        return power.windows_wake_check(runner)

    def test_not_ready(self):
        v = self.run_check("NENHUM\n", "NENHUM\n", "    HiberbootEnabled    REG_DWORD    0x1\n")
        self.assertFalse(v["ready"])
        self.assertTrue(v["fast_startup"])
        self.assertEqual(len(v["problems"]), 3)

    def test_ready(self):
        v = self.run_check("Realtek PCIe GbE Family Controller\n", "Realtek PCIe GbE Family Controller\n",
                           "    HiberbootEnabled    REG_DWORD    0x0\n")
        self.assertTrue(v["ready"])
        self.assertEqual(v["problems"], [])


class PowerRouteTest(LinkTestBase):
    def test_route_requires_telemetry(self):
        c = self.paired()
        st, out = c.request("GET", "/api/v1/power/info")
        self.assertEqual(st, 200)
        self.assertIn("lan", out)
        c2 = self.paired("B", scopes=["assistant"])
        st, _ = c2.request("GET", "/api/v1/power/info")
        self.assertEqual(st, 403)


if __name__ == "__main__":
    unittest.main()

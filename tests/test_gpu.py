"""Telemetria da GPU via nvidia-smi (link/gpu.py), com runner falso."""
import subprocess
import unittest

from link.gpu import GpuSampler, parse

SAMPLE = "NVIDIA GeForce RTX 5060, 37, 4722, 8151, 47.17, 28.50, 30, 2565\n"


class GpuTests(unittest.TestCase):
    def test_parse_real_line(self):
        g = parse(SAMPLE)[0]
        self.assertEqual(g["name"], "NVIDIA GeForce RTX 5060")
        self.assertEqual(g["usage_percent"], 37)
        self.assertEqual(g["vram_total_mb"], 8151)
        self.assertEqual(g["temperature_c"], 47.2)
        self.assertEqual(g["power_w"], 28.5)

    def test_unsupported_fields_are_none_not_zero(self):
        g = parse("GPU, [N/A], 1, 2, [Not Supported], N/A, , 3")[0]
        for k in ("usage_percent", "temperature_c", "power_w", "fan_percent"):
            self.assertIsNone(g[k], k)

    def test_garbage_is_ignored(self):
        self.assertEqual(parse("erro qualquer\n\n"), [])

    def test_no_nvidia_smi_means_none(self):
        self.assertIsNone(GpuSampler(exe="", runner=lambda c: SAMPLE).sample())

    def test_cache_and_backoff(self):
        calls = []

        def runner(cmd):
            calls.append(cmd)
            return SAMPLE

        s = GpuSampler(exe="nvidia-smi", runner=runner, ttl=60)
        self.assertEqual(s.sample()[0]["clock_mhz"], 2565)
        s.sample()
        self.assertEqual(len(calls), 1, "dentro do TTL não roda de novo")
        self.assertIn("--format=csv,noheader,nounits", calls[0])

        def failing(cmd):
            raise subprocess.CalledProcessError(9, cmd)

        f = GpuSampler(exe="nvidia-smi", runner=failing, ttl=0)
        self.assertIsNone(f.sample())


if __name__ == "__main__":
    unittest.main()

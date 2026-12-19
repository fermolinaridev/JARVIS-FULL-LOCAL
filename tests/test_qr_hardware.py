"""QR do pareamento (lido por um decodificador independente) e perguntas de hardware sem LLM."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from link import audio, hardware, qr  # noqa: E402


def decode(m):
    """Lê a matriz como um leitor faria: formato, máscara, zigue-zague, blocos e síndromes zeradas."""
    n = len(m)
    ver = (n - 17) // 4
    fmt = sum(m[8][n - 1 - i] << i for i in range(8)) | sum(m[n - 15 + i][8] << i for i in range(8, 15))
    raw = fmt ^ 0x5412
    assert raw >> 13 == 0, "nível M"
    mask = raw >> 10 & 7
    # valores publicados na norma para M, máscaras 0..7
    assert fmt == (0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0)[mask]

    def reserved(r, c):
        if r == 6 or c == 6 or (r < 9 and c < 9) or (r < 9 and c >= n - 8) or (r >= n - 8 and c < 9):
            return True
        if ver >= 7 and ((r < 6 and c >= n - 11) or (c < 6 and r >= n - 11)):
            return True
        return any(abs(r - a) <= 2 and abs(c - b) <= 2 for a in qr.ALIGN[ver] for b in qr.ALIGN[ver]
                   if (a, b) not in ((6, 6), (6, n - 7), (n - 7, 6)))

    bits, up, c = [], True, n - 1
    while c > 0:
        if c == 6:
            c -= 1
        for r in (range(n - 1, -1, -1) if up else range(n)):
            for cc in (c, c - 1):
                if not reserved(r, cc):
                    bits.append(m[r][cc] ^ (qr.MASKS[mask](r, cc) == 0))
        up, c = not up, c - 2
    words = iter(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits) - 7, 8))
    n_ecc, groups = qr.BLOCKS[ver]
    sizes = [k for q, k in groups for _ in range(q)]
    blocks = [[] for _ in sizes]
    for i in range(max(sizes)):
        for b, k in zip(blocks, sizes):
            if i < k:
                b.append(next(words))
    data = [w for b in blocks for w in b]
    for _ in range(n_ecc):
        for b in blocks:
            b.append(next(words))
    for b in blocks:
        for i in range(n_ecc):
            s = 0
            for w in b:
                s = qr._mul(s, qr.EXP[i]) ^ w
            assert s == 0, "síndrome"
    s = "".join(format(w, "08b") for w in data)
    assert s[:4] == "0100"
    k = 8 if ver < 10 else 16
    size = int(s[4:4 + k], 2)
    return bytes(int(s[4 + k + 8 * i:12 + k + 8 * i], 2) for i in range(size)).decode()


class QrTest(unittest.TestCase):
    def test_every_version_reads_back(self):
        seen = set()
        for size in (1, 20, 40, 60, 80, 100, 120, 150, 178, 210):
            text = ("jarvis-link://pair?v=1&fp=" + "9c79Ab" * 60)[:size]
            m = qr.matrix(text)
            seen.add((len(m) - 17) // 4)
            self.assertEqual(decode(m), text)
        self.assertEqual(seen, set(range(1, 11)))

    def test_known_capacity_and_limits(self):
        self.assertEqual(len(qr.matrix("a" * 14)), 21)
        self.assertEqual(len(qr.matrix("a" * 15)), 25)   # 1-M guarda 14 bytes
        self.assertEqual(len(qr.matrix("a" * 213)), 57)  # 10-M guarda 213
        with self.assertRaises(ValueError):
            qr.matrix("a" * 214)

    def test_known_ecc(self):
        # exemplo clássico: "HELLO WORLD" em 1-M
        data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
        self.assertEqual(qr.ecc(data, 10), [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])

    def test_svg_has_only_shapes(self):
        s = qr.svg("jarvis-link://pair?x=<script>")
        self.assertTrue(s.startswith("<svg"))
        self.assertNotIn("script", s)


TELE = {"gpu": {"temperature_c": 54, "usage_percent": 31, "vram_used_mb": 3072, "vram_total_mb": 8192},
        "cpu": {"temperature_c": 61.4, "usage_percent": 12.3},
        "ram": {"percent": 50, "used_gb": 8.1, "total_gb": 16.2, "available_gb": 8.1},
        "disks": [{"mount": "C:\\", "free_gb": 120.4, "percent": 70}]}


class HardwareTest(unittest.TestCase):
    def test_questions(self):
        for text, want in {
            "JARVIS, qual é a temperatura da placa de vídeo?": ("temp", "gpu"),
            "temperatura da GPU": ("temp", "gpu"), "quantos graus está o processador?": ("temp", "cpu"),
            "qual a temperatura do computador": ("temp", "pc"),
            "como está o computador?": ("use", "pc"), "quanto de memória RAM está livre?": ("free", "ram"),
            "quanto espaço tem no disco": ("free", "disk"), "quanto espaço livre no PC": ("free", "disk"),
            "qual o uso da CPU": ("use", "cpu"), "quanto de VRAM está sendo usada?": ("use", "vram"),
            "quantos FPS estou fazendo?": ("fps", "game"),
        }.items():
            self.assertEqual(hardware.parse(text), want, text)

    def test_general_questions_go_to_the_llm(self):
        for text in ("qual a temperatura ideal de uma GPU?", "qual a melhor placa de vídeo?", "quanto custa uma RTX 5060",
                     "como funciona a memória RAM", "qual a temperatura em Campinas", "como está o tempo",
                     "como diminuir a temperatura do processador", "quantos FPS são recomendados?",
                     "anota comprar um SSD", "qual o preço do ssd"):
            self.assertIsNone(hardware.parse(text), text)

    def test_answers_and_missing_sensor(self):
        self.assertEqual(hardware.say("temp", "gpu", TELE), "A placa de vídeo está a 54 graus, senhor.")
        self.assertIn("54 graus e o processador está a 61", hardware.say("temp", "pc", TELE))
        self.assertIn("não está disponível", hardware.say("temp", "cpu", {"cpu": {"temperature_c": None}}))
        self.assertIn("120 gigas livres", hardware.say("free", "disk", TELE))
        self.assertIn("5,0 gigas livres", hardware.say("free", "vram", TELE))
        self.assertIn("Não há medição", hardware.say("fps", "game", {}, {"fps_current": None}))


class AudioTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "só Windows")
    def test_read_only(self):
        out = audio.output()
        if out is None:
            self.skipTest("sem saída de áudio")
        self.assertTrue(0 <= out["volume"] <= 100)
        self.assertIsInstance(out["muted"], bool)


if __name__ == "__main__":
    unittest.main()

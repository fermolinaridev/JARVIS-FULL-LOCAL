"""Atalhos sem LLM do brain: falhas medidas do 4b (docs/PERFORMANCE.md) e falsos positivos."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import brain  # noqa: E402
import tools  # noqa: E402


class _Memory:
    def __init__(self):
        self.messages = []

    def add_message(self, role, content, **extra):
        self.messages.append((role, content))


def run(text, result=None):
    """Nome/argumentos da ferramenta chamada e a frase final (None = iria para o LLM)."""
    b = brain.Brain.__new__(brain.Brain)
    b.memory = _Memory()
    calls = []

    def fake(name, args):
        calls.append((name, args))
        return json.dumps(result if result is not None else {"ok": True})

    with mock.patch.object(brain, "call_tool", fake):
        gen = b._intent_shortcut(text)
        assert not calls, "consultar o atalho não pode executar nada"
        if gen is None:
            return None, ""
        events = list(gen)
    return calls[0], events[-1]["full_text"]


class ShortcutTest(unittest.TestCase):
    def test_remember(self):
        call, msg = run("Lembra que minha cor favorita é azul.")
        self.assertEqual(call, ("remember", {"key": "minha cor favorita", "value": "azul"}))
        self.assertIn("lembrar", msg)
        call, _ = run("lembre-se que eu estaciono no segundo andar")
        self.assertEqual(call[1]["value"], "eu estaciono no segundo andar")
        self.assertIn("Não consegui", run("lembra que o portão é azul", {"ok": False})[1])

    def test_remember_does_not_catch_questions_or_reminders(self):
        for text in ("você lembra qual é minha cor favorita?", "me lembra de ligar para o João", "lembra de mim?"):
            self.assertIsNone(run(text)[0], text)

    def test_clock_never_goes_to_the_model(self):
        def at(time):
            return {"date": "2026-12-22", "time": time, "weekday": "terça-feira"}
        for text in ("que horas são?", "Jarvis, que horas são agora?", "me diz que horas são"):
            call, msg = run(text, at("15:38"))
            self.assertEqual((call[0], msg[:27]), ("get_current_time", "São 15 horas e 38 minutos, "), text)
        self.assertIn("É 1 hora e 1 minuto,", run("que horas são", at("01:01"))[1])
        self.assertIn("É meia-noite e 5 minutos,", run("que horas são", at("00:05"))[1])
        for text in ("que dia é hoje?", "qual a data de hoje?", "que dia da semana é hoje"):
            self.assertIn("terça-feira, 22 de dezembro de 2026", run(text, at("15:38"))[1], text)
        for text in ("que horas são em Tóquio?", "que horas abre o mercado?"):
            self.assertIsNone(run(text)[0], text)

    def test_next_track(self):
        for text in ("pula essa faixa", "próxima música", "próxima", "Pula!"):
            self.assertEqual(run(text)[0][0], "media_next", text)
        for text in ("qual a próxima reunião?", "quando é o próximo feriado"):
            self.assertIsNone(run(text)[0], text)

    def test_clipboard(self):
        self.assertIn("abc", run("o que tem na área de transferência?", {"text": "abc"})[1])
        self.assertIn("próprio computador", run("lê a área de transferência", {"ok": False, "error": "x"})[1])

    def test_open_app_ignores_where_and_politeness(self):
        for text in ("abre o whatsapp", "Abra o WhatsApp no PC", "abrir WhatsApp pelo computador", "Jarvis, abre o app do whatsapp aqui no pc, por favor",
                     "abre o aplicativo whatsapp pra mim"):
            self.assertEqual(run(text)[0], ("open_app", {"name": "whatsapp"}), text)
        self.assertEqual(run("abre o bloco de notas")[0][1]["name"], "bloco de notas")
        self.assertIn("Pelo celular", run("abre o steam", {"ok": False, "error": "este aplicativo não está liberado para dispositivos remotos"})[1])

    def test_spotify_playlist(self):
        ok = {"ok": True, "playlist": "Sertanejo Bruto"}
        for text in ("abre a playlist sertanejo bruto no spotify", "Jarvis, abrir a playlist Sertanejo Bruto no meu Spotify, aqui no PC",
                     "toca a minha playlist sertanejo bruto no spotify", "coloca a playlist sertanejo bruto do spotify pra mim",
                     "Jarvis abrir e tocar playlist Sertanejo Bruto no Spotify", "pesquisa a playlist sertanejo bruto no spotify"):
            call, msg = run(text, ok)
            self.assertEqual(call, ("spotify", {"query": "sertanejo bruto"}), text)
            self.assertIn("dar o play", msg)
        self.assertIn("Ainda não tenho o link", run("abre a playlist churrasco no spotify")[1])
        with mock.patch.object(brain, "find_playlist", lambda n: None):
            self.assertIsNone(run("toca a playlist churrasco")[0])
        with mock.patch.object(brain, "find_playlist", lambda n: ("Churrasco", "x")):
            self.assertEqual(run("toca a playlist churrasco")[0][0], "spotify")

    def test_spotify_never_claims_to_be_playing(self):
        call, msg = run("toca jorge e mateus no spotify")
        self.assertEqual(call, ("spotify", {"query": "jorge e mateus"}))
        self.assertNotIn("Tocando", msg)
        self.assertEqual(run("abre o spotify")[0], ("spotify", {}))


class PlaylistTest(unittest.TestCase):
    A, B = "A" * 22, "B" * 22

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.object(tools, "PLAYLISTS_FILE", Path(d.name) / "playlists.json")
        p.start()
        self.addCleanup(p.stop)

    def save(self, name, clip):
        with mock.patch.object(tools, "clipboard_get", lambda: {"text": clip}):
            return tools.save_playlist(name)

    def test_save_and_find(self):
        self.assertTrue(self.save("Sertanejo Bruto", f"https://open.spotify.com/intl-pt/playlist/{self.A}?si=xyz")["ok"])
        self.assertTrue(self.save("Sertanejo Universitário", f"spotify:playlist:{self.B}")["ok"])
        self.assertEqual(tools.find_playlist("sertanejo universitario")[1], self.B)
        self.assertEqual(tools.find_playlist("bruto sertanejo")[1], self.A)
        self.assertIsNone(tools.find_playlist("sertanejo"))
        self.save("sertanejo bruto", f"spotify:playlist:{self.B}")  # mesmo nome: troca o link
        self.assertEqual(len(tools._load_playlists()), 2)

    def test_refuses_what_is_not_a_playlist_link(self):
        for clip in ("minha senha", "", f"https://open.spotify.com/track/{self.A}", "spotify:playlist:curto"):
            self.assertFalse(self.save("x", clip)["ok"], clip)

    def test_opens_the_playlist_itself(self):
        self.save("Sertanejo Bruto", f"spotify:playlist:{self.A}")
        opened = []
        with mock.patch.object(tools.os, "startfile", opened.append, create=True):
            self.assertFalse(tools.spotify("sertanejo bruto")["playing"])
            tools.spotify("ana castela")
        self.assertEqual(opened, [f"spotify:playlist:{self.A}", "spotify:search:ana%20castela"])


if __name__ == "__main__":
    unittest.main()

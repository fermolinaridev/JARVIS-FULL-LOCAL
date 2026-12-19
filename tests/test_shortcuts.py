"""Atalhos sem LLM do brain: falhas medidas do 4b (docs/PERFORMANCE.md) e falsos positivos."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import brain  # noqa: E402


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

    def test_next_track(self):
        for text in ("pula essa faixa", "próxima música", "próxima", "Pula!"):
            self.assertEqual(run(text)[0][0], "media_next", text)
        for text in ("qual a próxima reunião?", "quando é o próximo feriado"):
            self.assertIsNone(run(text)[0], text)

    def test_clipboard(self):
        self.assertIn("abc", run("o que tem na área de transferência?", {"text": "abc"})[1])
        self.assertIn("próprio computador", run("lê a área de transferência", {"ok": False, "error": "x"})[1])


if __name__ == "__main__":
    unittest.main()

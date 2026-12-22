"""Groq opcional: o que pode sair do PC, e a volta ao modelo local em qualquer falha."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import brain  # noqa: E402
import online_ai  # noqa: E402
import tools  # noqa: E402

KEY = "gsk_" + "teste0" * 6


def reply(status=200, content="Brasília, Senhor.", **headers):
    r = mock.Mock(status_code=status, headers={k.replace("_", "-"): v for k, v in headers.items()})
    r.json.return_value = {"choices": [{"message": {"content": content}}]}
    return r


class _Memory:
    def __init__(self):
        self.messages = [("user", "SEGREDO do histórico local")]

    def add_message(self, role, content, **extra):
        self.messages.append((role, content))

    def messages_for_model(self, prompt):
        return []


class Base(unittest.TestCase):
    def setUp(self):
        online_ai._recent, online_ai._recent_at = [], 0.0
        online_ai._pause_until.clear()
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": KEY})
        env.start()
        self.addCleanup(env.stop)
        p = mock.patch.object(online_ai.requests, "post", return_value=reply())
        self.post = p.start()
        self.addCleanup(p.stop)
        out = mock.patch("builtins.print")
        self.print = out.start()
        self.addCleanup(out.stop)

    def think(self, text):
        b = brain.Brain.__new__(brain.Brain)
        b.memory = _Memory()
        b._stream_chat = lambda messages: iter([{"message": {"content": "resposta local"}}])
        return list(b.think(text)), b.memory


class RoutingTest(Base):
    def test_general(self):
        for t in ("qual a capital da Austrália?", "Jarvis, quem ganhou a Copa de 2022?", "me explica o que é um buraco negro",
                  "por que o céu é azul?", "como fazer arroz soltinho", "quanto é 15% de 240?", "o que é um computador quântico?",
                  "em que ano o homem foi à Lua?"):
            self.assertTrue(online_ai.is_general_question(t), t)

    def test_personal_or_pc_stays_local(self):
        for t in ("qual é a minha cor favorita?", "o que eu tenho na agenda amanhã?", "quais são as notas de hoje?", "que horas são?",
                  "que dia é hoje?", "quem é você?", "o que está aberto no computador?", "qual é a senha do wifi?",
                  "como está o PC?", "o que tem na pasta Downloads?", "quem é fulano@email.com?", "de quem é o número 11999998888?",
                  "o que você lembra de mim?", "anota que preciso comprar pão", "fecha a janela", "bom dia", "e no Brasil?"):
            self.assertFalse(online_ai.is_general_question(t), t)

    def test_follow_up_only_after_an_online_answer(self):
        online_ai.ask("qual a capital do Brasil?")
        self.assertTrue(online_ai.is_general_question("e da Argentina?"))
        self.assertFalse(online_ai.is_general_question("e da minha irmã?"))
        online_ai._recent_at -= online_ai.FOLLOW_UP_S + 1
        self.assertFalse(online_ai.is_general_question("e da Argentina?"))


class AskTest(Base):
    def test_only_the_question_leaves(self):
        events, memory = self.think("qual a capital do Brasil?")
        self.assertEqual(events[-1]["full_text"], "Brasília, Senhor.")
        self.assertEqual(memory.messages[-1], ("assistant", "Brasília, Senhor."))
        (url,), kw = self.post.call_args
        self.assertTrue(url.startswith("https://api.groq.com/"))
        self.assertFalse(kw["allow_redirects"])
        self.assertNotIn("verify", kw)
        self.assertEqual([m["role"] for m in kw["json"]["messages"]], ["system", "user"])
        self.assertNotIn("SEGREDO", json.dumps(kw["json"], ensure_ascii=False))

    def test_without_key_nothing_leaves(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}), \
                mock.patch.object(online_ai, "KEY_FILE", Path(d, "groq_key.txt")):
            for content in (None, "", "cole a chave aqui"):
                if content is not None:
                    online_ai.KEY_FILE.write_text(content, encoding="utf-8")
                events, _ = self.think("qual a capital do Brasil?")
                self.assertEqual(events[-1]["full_text"], "resposta local")
            self.post.assert_not_called()
            online_ai.KEY_FILE.write_text(f"{KEY}\r\n", encoding="utf-8-sig")  # como o Bloco de Notas pode salvar
            self.assertEqual(online_ai.api_key(), KEY)

    def test_failures_fall_back_to_local(self):
        for effect in (requests.ConnectionError(), requests.Timeout(), [reply(401)], [reply(429), reply(429)], [reply(500)], [reply(200, "")]):
            with self.subTest(effect=effect):
                online_ai._pause_until.clear()
                self.post.side_effect = effect
                events, _ = self.think("qual a capital do Brasil?")
                self.assertEqual(events[-1]["full_text"], "resposta local")
        self.assertNotIn(KEY, str(self.print.call_args_list))

    def test_quota_pauses_online(self):
        self.post.side_effect = [reply(429), reply(429)]
        self.think("qual a capital do Brasil?")
        self.think("qual a capital do Chile?")
        self.assertEqual(self.post.call_count, 2)

    def test_second_model_covers_the_first(self):
        self.post.side_effect = [reply(429, retry_after="5"), reply(), reply()]
        for _ in range(2):
            self.assertEqual(online_ai.ask("qual a capital do Brasil?"), "Brasília, Senhor.")
        used = [c.kwargs["json"]["model"] for c in self.post.call_args_list]
        self.assertEqual(used, [online_ai.MODELS[0], online_ai.MODELS[1], online_ai.MODELS[1]])
        self.assertLess(online_ai._pause_until[online_ai.MODELS[0]] - online_ai.time.monotonic(), 6)

    def test_search_refused_retries_without_it(self):
        self.post.side_effect = [reply(413), reply()]
        self.assertEqual(online_ai.ask("qual a capital do Brasil?"), "Brasília, Senhor.")
        self.assertIn("tools", self.post.call_args_list[0].kwargs["json"])
        self.assertNotIn("tools", self.post.call_args_list[1].kwargs["json"])

    def test_answer_is_speakable(self):
        self.assertEqual(online_ai._clean("**Brasí\u2011lia**【2†L6-L10】, veja [aqui](https://x.com/a).\n- item"), "Brasí-lia, veja aqui. item")

    def test_key_folder_is_not_readable_by_tools(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tools, "PLAYLISTS_FILE", Path(d, "playlists.json")):
            Path(d, "groq_key.txt").write_text(KEY, encoding="utf-8")
            self.assertNotIn(KEY, json.dumps(tools.read_file(str(Path(d, "groq_key.txt")))))


if __name__ == "__main__":
    unittest.main()

"""Perguntas gerais pela Groq (opcional). Sem chave, tudo continua no modelo local.

O que sai do PC: a pergunta e, para dar sequência ao assunto, as últimas trocas que já passaram por aqui.
Nunca saem: histórico da conversa local, memória, notas, agenda, arquivos ou resultado de ferramentas.
A frase precisa parecer pergunta geral E não citar nada do usuário ou do PC; na dúvida, fica local.
"""
from __future__ import annotations

import os
import re
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import requests

URL = "https://api.groq.com/openai/v1/chat/completions"
# O plano grátis limita cada modelo em separado (8 mil tokens/min, 100 perguntas/dia): o segundo cobre a espera do primeiro.
MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
KEY_FILE = Path(os.environ.get("JARVIS_LINK_DATA") or Path(__file__).resolve().parent / "link_data") / "groq_key.txt"
TIMEOUT = (4, 25)
FOLLOW_UP_S = 600  # depois disso, "e quantos habitantes tem?" já é outro assunto

PROMPT = (
    "Você é JARVIS, assistente pessoal formal, elegante e de humor sutil. Trate o usuário por \"{title}\". "
    "Responda em português brasileiro, em 1 a 3 frases curtas; estenda-se só se pedirem detalhes. "
    "A resposta será lida em voz alta: sem markdown, listas, links, emojis ou símbolos. "
    "Hoje é {today}. Pesquise na web quando a resposta depender de fatos recentes; se não tiver certeza, diga. "
    "Você só responde perguntas aqui: nunca diga que executou uma ação no computador."
)

_ASKS = re.compile(
    r"^(?:e\s+)?(?:(?:me\s+)?(?:explica|explique|diz|diga|fala|fale|conta|conte|ensina|ensine|resume|resuma|define|defina)\b"
    r"|(?:voce\s+)?(?:sabe|pode|consegue)\s+me\s+(?:dizer|explicar|falar|contar)\b"
    r"|(?:o\s+)?que\b|(?:por\s?que|porque)\b|quem\b|qual\b|quais\b|quand[oa]\b|quant[oa]s?\b|onde\b|como\b"
    r"|(?:em|de|para|pra|com|a|ate)\s+(?:que|quem|qual|quais|quanto|quando|onde)\b"
    r"|existe[m]?\b|sera\s+que\b|e\s+verdade\b|(?:pesquisa|pesquise|procura|procure)\s+(?:na\s+(?:internet|web)\s+)?(?:sobre|quem|qual|quanto|quando|o\s+que|como)\b)")

# Coisas do usuário, do JARVIS ou do PC: só o modelo local, que tem as ferramentas e a memória.
_LOCAL = re.compile(
    r"\b(?:eu|meu|meus|minha|minhas|mim|comigo|nosso|nossa|nossos|nossas|jarvis|voce|voces|seu|sua|seus|suas|te|ti"
    r"|lembr\w*|anot\w*|notas?|agend\w*|compromissos?|reuni\w+|tarefas?|alarmes?|despertador|timer|senhas?|cpf|rg|cartao"
    r"|arquivos?|pastas?|diretorios?|area\s+de\s+transferencia|clipboard|copiei|copiad\w+|tela|janelas?|abert[oa]s?|processos?"
    r"|(?:o|do|no|neste|nesse|deste|desse|ao)\s+(?:pc|computador|celular|sistema)|aqui|volume|tocando|musica\s+atual"
    r"|que\s+horas|horas\s+sao|que\s+dia|data\s+de\s+hoje|dia\s+(?:e|da\s+semana)|cotidian\w*|bateria|modo|c:|d:)\b|[\\@]|\d{6,}")
_FOLLOW_UP = re.compile(r"^e\s+(?:se\b|n?[oa]s?\b|em\b|d[aeo]s?\b|quant|qua|quem|onde|como|por\s?que|o\s+que|depois|antes)")

_lock = threading.Lock()
_recent: list[tuple[str, str]] = []
_recent_at = 0.0
_pause_until: dict[str, float] = {}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def api_key() -> str | None:
    """Lida a cada pergunta: colar a chave no arquivo já vale, sem reiniciar."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        try:
            key = KEY_FILE.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError):
            return None
    return key if re.fullmatch(r"[A-Za-z0-9_-]{20,200}", key) else None


def is_general_question(text: str) -> bool:
    t = re.sub(r"^(?:(?:ei|ola|oi)[, ]+)?jarvis[,.!: ]+", "", _fold(text))
    if not 6 <= len(t) <= 600 or _LOCAL.search(t):
        return False
    fresh = bool(_recent) and time.monotonic() - _recent_at < FOLLOW_UP_S
    return bool(_ASKS.match(t)) or (fresh and bool(_FOLLOW_UP.match(t)))


def available() -> bool:
    return any(time.monotonic() >= _pause_until.get(m, 0.0) for m in MODELS) and api_key() is not None


def _clean(text: str) -> str:
    text = re.sub(r"【[^】]*】", "", text)                      # marcas de citação da busca
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"^\s*(?:#{1,6}|[-*•])\s+", "", text, flags=re.M)
    text = re.sub(r"[*`]+", "", text)
    text = text.replace("\u2011", "-")  # hífen especial que a voz não lê
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.;!?])", r"\1", text).strip()


def _pause_all(seconds: float) -> None:
    for model in MODELS:
        _pause_until[model] = time.monotonic() + seconds


def _retry_after(r: requests.Response) -> float:
    try:
        return min(max(float(r.headers.get("retry-after")), 1.0), 3600.0)
    except (TypeError, ValueError):
        return 60.0


def _post(model: str, messages: list[dict], key: str, search: bool) -> requests.Response:
    body: dict = {"model": model, "messages": messages, "max_completion_tokens": 2048,
                  "reasoning_effort": "low", "include_reasoning": False, "stream": False}
    if search:
        body.update(tools=[{"type": "browser_search"}], tool_choice="auto")
    # Sem redirecionamento: a chave só vai para o endereço acima.
    return requests.post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT, allow_redirects=False)


def ask(question: str, title: str = "Senhor") -> str | None:
    """Resposta pronta para a voz, ou None: quem chamou segue com o modelo local."""
    global _recent, _recent_at
    key = api_key()
    if key is None:
        return None
    with _lock:
        past = list(_recent) if time.monotonic() - _recent_at < FOLLOW_UP_S else []
    messages = [{"role": "system", "content": PROMPT.format(title=title, today=datetime.now().strftime("%d/%m/%Y"))}]
    for q, a in past:
        messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    messages.append({"role": "user", "content": question})
    answer = ""
    for model in MODELS:
        if time.monotonic() < _pause_until.get(model, 0.0):
            continue
        try:
            r = _post(model, messages, key, search=True)
            if r.status_code in (400, 403, 413):  # a busca foi recusada: tenta uma vez sem ela
                print(f"[ONLINE] busca recusada (HTTP {r.status_code}); tentando sem ela", flush=True)
                r = _post(model, messages, key, search=False)
            if r.status_code == 429:  # cota deste modelo: o próximo tem a dele
                _pause_until[model] = time.monotonic() + _retry_after(r)
                print(f"[ONLINE] cota de {model} esgotada por ora", flush=True)
                continue
            if r.status_code != 200:
                # Só o código: o corpo do erro pode repetir a pergunta ou a conta.
                print(f"[ONLINE] Groq respondeu HTTP {r.status_code}; usando o modelo local", flush=True)
                _pause_all(600 if r.status_code == 403 else 30)
                return None
            answer = _clean(r.json()["choices"][0]["message"].get("content") or "")
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            print(f"[ONLINE] sem resposta da Groq ({type(e).__name__}); usando o modelo local", flush=True)
            _pause_all(30)
            return None
        break
    if not answer:
        return None
    with _lock:
        _recent = (past + [(question, answer[:1500])])[-3:]
        _recent_at = time.monotonic()
    return answer

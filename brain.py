"""Cérebro: integração com Ollama, gerenciamento da conversa e tool-calling.

Inclui um *intent matcher* determinístico — comandos comuns de voz
(volume, mídia, abrir apps/youtube/spotify) são detectados por regex e executados
sem passar pelo LLM. Isso garante latência baixa e 0% de "alucinação de ação"
em modelos pequenos como qwen3:8b.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator

import ollama
import requests

import online_ai
from config import KEEP_ALIVE, MAX_TOOL_ITERATIONS, MODEL_NAME, NUM_CTX, OLLAMA_HOST, SYSTEM_PROMPT, THINK, USER_TITLE
from link.hardware import parse as parse_hardware
from link.weather import parse_request
from memory import Memory
from tools import TOOL_SCHEMAS, call_tool, find_playlist

# Modo desenvolvedor (link/modes.py) mantém o modelo residente por mais tempo.
KEEP_ALIVE_OVERRIDE: str | None = None


def _to_dict(obj: Any) -> Any:
    """Normaliza respostas do cliente Ollama (pydantic ou dict) para dict puro."""
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    return obj


# "no PC", "aqui no computador", "por favor": diz onde ou como, não faz parte do nome pedido.
_PLACE = re.compile(r"(?:\s*,?\s+(?:(?:aqui\s+)?(?:no|pelo|do)\s+(?:meu\s+)?(?:pc|computador)|por favor|p(?:a)?ra mim|agora))+$")


class Brain:
    def __init__(self, memory: Memory, model: str = MODEL_NAME) -> None:
        self.memory = memory
        self.model = model
        self.client = ollama.Client(host=OLLAMA_HOST)

    def health_check(self) -> tuple[bool, str]:
        """Verifica se Ollama está rodando e o modelo configurado existe."""
        try:
            r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=3)
            r.raise_for_status()
            models = r.json().get("models", [])
            names = [m.get("name", "") for m in models]
            if not any(self.model == n or n.startswith(self.model + ":") for n in names):
                available = ", ".join(names) if names else "nenhum"
                return (
                    False,
                    f"modelo '{self.model}' indisponível (instale com: ollama pull {self.model}). Encontrados: {available}",
                )
            return (True, f"online — modelo '{self.model}' pronto")
        except requests.exceptions.ConnectionError:
            return (False, "Ollama offline. Inicie com: ollama serve")
        except requests.exceptions.Timeout:
            return (False, "Ollama não respondeu (timeout)")
        except Exception as e:
            return (False, f"erro: {e}")

    def _stream_chat(self, messages: list[dict]) -> Iterator[dict[str, Any]]:
        """Wrapper que abstrai streaming do Ollama. Yielda chunks com 'message'."""
        try:
            stream = self.client.chat(
                model=self.model,
                messages=messages,
                tools=TOOL_SCHEMAS,
                # Temperatura baixa: modelos pequenos viram preguiçosos com tool-calling
                # quando temp é alta (alucinam ação em vez de chamar a função).
                options={
                    "num_ctx": NUM_CTX,
                    "temperature": 0.5,
                    "top_p": 0.9,
                },
                stream=True,
                # Sem "thinking": o raciocínio oculto do qwen3 custava ~30 s
                # antes da primeira palavra (JARVIS_THINK=1 religa).
                think=THINK,
                keep_alive=KEEP_ALIVE_OVERRIDE or KEEP_ALIVE,
            )
        except Exception as e:
            raise RuntimeError(f"falha ao consultar Ollama: {e}") from e
        for chunk in stream:
            yield _to_dict(chunk)

    # --- Intent shortcuts: comandos comuns que NÃO passam pelo LLM ---
    # Cada item é (regex, função-handler). O handler recebe o match e é um
    # gerador que yielda os mesmos eventos do think() normal.

    def _intent_shortcut(self, user_input: str) -> Iterator[dict[str, Any]] | None:
        text = user_input.strip().lower()
        # Limpa pontuação e remove acentos pra match robusto
        norm = re.sub(r"[!?.,]+$", "", text)
        norm = norm.replace("á", "a").replace("ã", "a").replace("â", "a") \
                   .replace("é", "e").replace("ê", "e") \
                   .replace("í", "i") \
                   .replace("ó", "o").replace("ô", "o").replace("õ", "o") \
                   .replace("ú", "u").replace("ç", "c")

        # ---- HARDWARE ---- (antes do clima: "temperatura da placa de vídeo" não é uma cidade)
        hw = parse_hardware(user_input)
        if hw is not None:
            return self._exec_weather("hardware_status", {"measure": hw[0], "subject": hw[1]})

        # ---- CLIMA ---- (antes do resto: o nome da cidade pode conter qualquer palavra)
        weather = parse_request(user_input)
        if weather is not None:
            op, city, day = weather
            if op == "set":
                return self._exec_weather("set_weather_city", {"city": city})
            return self._exec_weather("get_weather", {"city": city, "day": day})

        # ---- MEMÓRIA ---- ("lembra que minha cor favorita é azul"): o 4b às vezes só dizia que guardou
        m = re.match(r"^\s*(?:jarvis[,\s]+)?(?:se\s+)?(?:lembr[ae](?:-se)?|memoriz[ae]|guard[ae])\s+(?:de\s+)?que\s+(.{3,300}?)[.!\s]*$",
                     user_input, re.I | re.S)
        if m:
            fact = m.group(1).strip()
            pair = re.match(r"^(.{2,60}?)\s+(?:é|são|eh)\s+(.+)$", fact, re.I | re.S)
            key, value = (pair.group(1), pair.group(2)) if pair else (fact[:60], fact)
            return self._exec_intent("remember", {"key": key.strip().lower(), "value": value.strip()},
                                     f"Vou me lembrar disso, {USER_TITLE}.")

        # ---- ÁREA DE TRANSFERÊNCIA ----
        if re.search(r"\b(o que|qual|le|leia|mostra|ler)\b.*\b(area de transferencia|clipboard)\b", norm):
            return self._exec_clipboard()

        # ---- HORA E DATA ---- (o 4b às vezes responde sem consultar o relógio, e erra)
        m = re.match(r"^(?:jarvis[, ]+)?(?:(?:me )?(?:diz|diga|fala|fale) )?(?:(que horas (?:sao|tem)|que hora e|horas)|(?:em )?que dia (?:e hoje|(?:da semana )?e hoje|da semana e|hoje e|estamos)|qual (?:e )?(?:a data|o dia) (?:de )?hoje)(?: agora)?(?: por favor)?$", norm)
        if m:
            return self._exec_clock(hour=bool(m.group(1)))

        # ---- DESLIGAR O PC ---- (a própria ferramenta pede a confirmação na tela)
        if re.match(r"^(jarvis[, ]+)?(por favor[, ]+)?(pode(s)? )?(desligar?|desligue)( o| meu| o meu)? (computador|pc)( por favor| agora| pra mim| para mim)*$", norm):
            return self._exec_intent("shutdown_pc", {}, f"Desligando o computador, {USER_TITLE}.")

        # ---- VOLUME ----
        if re.search(r"\b(aumenta|sobe|levanta|sube|incrementa)\b.*\bvolume\b|\bmais alto\b|\bvolume.*(mais alto|aumenta|sobe)", norm):
            steps = 8 if re.search(r"\b(muito|bem)\b", norm) else 4
            return self._exec_intent("volume_up", {"steps": steps},
                                     f"Volume aumentado, {USER_TITLE}.")
        if re.search(r"\b(diminui|abaixa|baixa|reduz|menor)\b.*\bvolume\b|\bmais baixo\b|\bvolume.*(mais baixo|diminui|abaixa)", norm):
            steps = 8 if re.search(r"\b(muito|bem)\b", norm) else 4
            return self._exec_intent("volume_down", {"steps": steps},
                                     f"Volume reduzido, {USER_TITLE}.")
        if re.search(r"\b(muta|mute|mudo|silencia|sem som|tira o som|desliga o som)\b", norm):
            return self._exec_intent("volume_mute", {},
                                     f"Som silenciado, {USER_TITLE}.")
        # "volume 50" / "coloca o volume em 30"
        m = re.search(r"\bvolume\b.*?(\d{1,3})\b|\b(\d{1,3})\s*por\s*cento\b", norm)
        if m:
            pct = int(m.group(1) or m.group(2))
            if 0 <= pct <= 100:
                return self._exec_intent("volume_set", {"percent": pct},
                                         f"Volume em {pct}%, {USER_TITLE}.")

        # ---- MÍDIA ----
        if re.search(r"\b(pausa|pause|para a musica|para a m[uú]sica|pausar)\b", norm):
            return self._exec_intent("media_play_pause", {},
                                     f"Pausado, {USER_TITLE}.")
        if re.search(r"\b(continua|continuar|retoma|despausa|play)\b(?!\s+lista|\s+book)", norm) and not re.search(r"toca\w*\s+\w", norm):
            return self._exec_intent("media_play_pause", {},
                                     f"Continuando, {USER_TITLE}.")
        # "próxima" sozinha ou com música/faixa; "qual a próxima reunião" não é mídia
        if re.search(r"\b(proxima|pula|pular|skip|avanca)\b.*\b(musica|faixa|track|video)\b|^(a )?(proxima|pula|skip|avanca)$", norm):
            return self._exec_intent("media_next", {},
                                     f"Próxima faixa, {USER_TITLE}.")
        if re.search(r"\b(anterior|volta a musica|volta a m[uú]sica|previous|track anterior)\b", norm):
            return self._exec_intent("media_prev", {},
                                     f"Faixa anterior, {USER_TITLE}.")

        # ---- SPOTIFY ----
        # "tocar X no spotify" / "toca X no spotify" / "spotify X"
        spoken = _PLACE.sub("", norm)
        m = re.match(r"^(?:jarvis[, ]+)?(?:salva|salvar|guarda|guardar)\s+(?:a\s+|essa\s+|esta\s+)?playlist\s+(?:como\s+)?(.+)$", spoken)
        if m:
            return self._exec_save_playlist(m.group(1).strip())
        # "abre/toca a playlist X no meu spotify": exige "spotify" ou uma playlist salva (o resto pode ser do YouTube)
        m = re.match(r"^(?:jarvis[, ]+)?(?:por favor[, ]+)?(?:(?:abr[aei]r?|toc\w+|coloc\w+|p[oõ]e|bota\w*|inicia\w*|pesquis\w+|procur\w+|busc\w+)\s+(?:e\s+)?)+(?:pra\s+tocar\s+)?(?:a\s+|o\s+|uma\s+|na\s+)?(?:minha\s+)?play\s?list\s+(?:d[aeo]\s+)?(.+)$", spoken)
        if m:
            name = re.sub(r"\s+(?:(?:no|na|do|pelo)\s+)?(?:meu\s+)?spotify\b.*$", "", m.group(1)).strip()
            if name and (name != m.group(1).strip() or find_playlist(name)):
                return self._exec_spotify_open(name, playlist=True)
        m = re.search(r"\b(?:toca\w*|coloca\w*|p[oõ]e)\s+(?:aquela\s+(?:do|de|da)\s+|musica\s+(?:do|de|da)\s+|m[uú]sica\s+(?:do|de|da)\s+)?(.+?)\s+(?:no|na|pelo|pela)\s+spotify\b", norm)
        if m:
            query = m.group(1).strip()
            return self._exec_spotify_open(query)
        m = re.search(r"\bspotify\b.*?(?:tocar|toca|coloca|p[oõ]e)\s+(.+)$", norm)
        if m:
            return self._exec_spotify_open(m.group(1).strip())
        # "abrir spotify" / "abre o spotify"
        if re.search(r"\babr[ei]r?\b.*\bspotify\b|^\s*spotify\s*$", norm):
            return self._exec_intent("spotify", {},
                                     f"Spotify aberto, {USER_TITLE}.")

        # ---- YOUTUBE ----
        # "procura X no youtube" / "youtube X"
        m = re.search(r"\b(?:procura|pesquisa|busca|toca|coloca)\s+(.+?)\s+no\s+youtube\b", norm)
        if m:
            return self._exec_intent("youtube", {"query": m.group(1).strip()},
                                     f"Buscando '{m.group(1).strip()}' no YouTube, {USER_TITLE}.")
        m = re.search(r"\byoutube\b\s+(.+)$", norm)
        if m and not re.search(r"^\s*(abr[ei]r?|abrir)", norm):
            return self._exec_intent("youtube", {"query": m.group(1).strip()},
                                     f"Buscando '{m.group(1).strip()}' no YouTube, {USER_TITLE}.")
        if re.search(r"\babr[ei]r?\b.*\byoutube\b|^\s*youtube\s*$", norm):
            return self._exec_intent("youtube", {},
                                     f"YouTube aberto, {USER_TITLE}.")

        # ---- APPS ----
        # "abre o notepad" / "abrir bloco de notas" / "abre calculadora"
        m = re.match(r"^\s*(?:jarvis[, ]+)?(?:abr[aei]r?|inicia|iniciar|liga|ligar)\s+(?:(?:o|a|os|as)\s+)?(?:(?:app|aplicativo|programa)\s+(?:d[aeo]\s+)?)?(.+)$", spoken)
        if m:
            target = m.group(1).strip()
            # Pula casos que já tratamos acima
            if not re.search(r"\b(youtube|spotify|volume|som|musica|m[uú]sica)\b", target):
                return self._exec_intent("open_app", {"name": target},
                                         f"Abrindo {target}, {USER_TITLE}.")

        return None  # nenhum match → cai no LLM normal

    def _exec_intent(self, tool_name: str, args: dict, confirm_msg: str) -> Iterator[dict]:
        """Executa uma tool diretamente e emite os eventos esperados."""
        yield {"type": "tool_call", "name": tool_name, "args": args}
        result = call_tool(tool_name, args)
        yield {"type": "tool_result", "name": tool_name, "result": result}
        if tool_name == "open_app" and not json.loads(result).get("ok"):
            blocked = "não está liberado" in str(json.loads(result).get("error"))
            confirm_msg = (f"Pelo celular eu não posso abrir {args.get('name')}, {USER_TITLE}. Peça no próprio computador." if blocked
                           else f"Não consegui abrir {args.get('name')}, {USER_TITLE}.")
        if tool_name == "shutdown_pc" and not json.loads(result).get("ok"):
            confirm_msg = f"O computador continua ligado, {USER_TITLE}."
        if tool_name == "remember" and not json.loads(result).get("ok"):
            confirm_msg = f"Não consegui guardar isso, {USER_TITLE}."
        yield {"type": "assistant_start"}
        for ch in confirm_msg:
            yield {"type": "token", "text": ch}
        yield {"type": "assistant_end", "full_text": confirm_msg}
        self.memory.add_message("assistant", confirm_msg)

    def _exec_clock(self, hour: bool) -> Iterator[dict]:
        yield {"type": "tool_call", "name": "get_current_time", "args": {}}
        result = call_tool("get_current_time", {})
        yield {"type": "tool_result", "name": "get_current_time", "result": result}
        now = json.loads(result)
        if hour:
            h, mi = (int(x) for x in now["time"].split(":"))
            msg = f"{'É' if h == 1 else 'São'} {h} hora{'' if h in (0, 1) else 's'}".replace("São 0 hora", "É meia-noite")
            msg += (f" e {mi} minuto{'' if mi == 1 else 's'}" if mi else "") + f", {USER_TITLE}."
        else:
            y, mo, d = now["date"].split("-")
            month = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")[int(mo) - 1]
            msg = f"Hoje é {now['weekday']}, {int(d)} de {month} de {y}, {USER_TITLE}."
        yield from self._say(msg)

    def _exec_clipboard(self) -> Iterator[dict]:
        yield {"type": "tool_call", "name": "clipboard_get", "args": {}}
        result = call_tool("clipboard_get", {})
        yield {"type": "tool_result", "name": "clipboard_get", "result": result}
        data = json.loads(result)
        text = data.get("text")
        if text is None:  # do celular a política recusa: o conteúdo pode ser uma senha
            msg = f"A área de transferência só pode ser lida no próprio computador, {USER_TITLE}."
        elif not text.strip():
            msg = f"A área de transferência está vazia, {USER_TITLE}."
        else:
            msg = f"Na área de transferência está: {text.strip()[:300]}"
        yield {"type": "assistant_start"}
        yield {"type": "token", "text": msg}
        yield {"type": "assistant_end", "full_text": msg}
        self.memory.add_message("assistant", msg)

    def is_shortcut(self, user_input: str) -> bool:
        """True se a frase se resolve sem LLM (nada é executado aqui: os geradores são preguiçosos)."""
        return self._intent_shortcut(user_input) is not None

    def _exec_weather(self, tool_name: str, args: dict) -> Iterator[dict]:
        """A frase vem pronta da ferramenta: o LLM não tem como inventar a temperatura."""
        yield {"type": "tool_call", "name": tool_name, "args": args}
        result = call_tool(tool_name, args)
        yield {"type": "tool_result", "name": tool_name, "result": result}
        msg = json.loads(result).get("text") or f"Não consegui consultar isso agora, {USER_TITLE}."
        yield {"type": "assistant_start"}
        yield {"type": "token", "text": msg}
        yield {"type": "assistant_end", "full_text": msg}
        self.memory.add_message("assistant", msg)

    def _exec_spotify_open(self, query: str, playlist: bool = False) -> Iterator[dict]:
        """Abre a playlist salva ou a busca. Não aperta play: a tecla de mídia retomaria outra música (ou pausaria a atual)."""
        yield {"type": "tool_call", "name": "spotify", "args": {"query": query}}
        result = call_tool("spotify", {"query": query})
        yield {"type": "tool_result", "name": "spotify", "result": result}
        data = json.loads(result)
        if not data.get("ok"):
            msg = f"Não consegui abrir o Spotify, {USER_TITLE}."
        elif data.get("playlist"):
            msg = f"Playlist {data['playlist']} aberta no Spotify, {USER_TITLE}. É só dar o play."
        elif playlist:
            msg = f"Ainda não tenho o link da playlist {query}, {USER_TITLE}. Abri a busca no Spotify."
        else:
            msg = f"Abri a busca por {query} no Spotify, {USER_TITLE}. É só escolher e dar o play."
        yield from self._say(msg)

    def _exec_save_playlist(self, name: str) -> Iterator[dict]:
        yield {"type": "tool_call", "name": "save_playlist", "args": {"name": name}}
        result = call_tool("save_playlist", {"name": name})
        yield {"type": "tool_result", "name": "save_playlist", "result": result}
        yield from self._say(f"Playlist {name} salva, {USER_TITLE}." if json.loads(result).get("ok") else
                             f"Não salvei, {USER_TITLE}. No computador, copie o link da playlist no Spotify e peça de novo por lá.")

    def _say(self, msg: str) -> Iterator[dict]:
        yield {"type": "assistant_start"}
        yield {"type": "token", "text": msg}
        yield {"type": "assistant_end", "full_text": msg}
        self.memory.add_message("assistant", msg)

    def think(self, user_input: str) -> Iterator[dict[str, Any]]:
        """
        Processa uma interação com streaming. Gera eventos:
          {"type": "tool_call", "name", "args"}
          {"type": "tool_result", "name", "result"}
          {"type": "assistant_start"}
          {"type": "token", "text"}
          {"type": "assistant_end", "full_text"}
          {"type": "error", "message"}
        """
        # 1) Tenta intent shortcut (comandos de voz comuns) — bypassa o LLM
        shortcut = self._intent_shortcut(user_input)
        if shortcut is not None:
            self.memory.add_message("user", user_input)
            yield from shortcut
            return

        # 2) Caso contrário, fluxo normal com o LLM
        self.memory.add_message("user", user_input)

        # Pergunta geral, com a chave da Groq configurada: só ela sai do PC. Qualquer falha segue no modelo local.
        if online_ai.is_general_question(user_input) and online_ai.available():
            yield {"type": "tool_call", "name": "pergunta_online", "args": {}}
            answer = online_ai.ask(user_input, USER_TITLE)
            yield {"type": "tool_result", "name": "pergunta_online", "result": json.dumps({"ok": answer is not None})}
            if answer is not None:
                yield from self._say(answer)
                return

        for _ in range(MAX_TOOL_ITERATIONS):
            full_content = ""
            tool_calls: list[Any] = []
            started = False

            try:
                for chunk in self._stream_chat(self.memory.messages_for_model(SYSTEM_PROMPT)):
                    msg = chunk.get("message") or {}
                    piece = msg.get("content") or ""
                    if piece:
                        if not started:
                            yield {"type": "assistant_start"}
                            started = True
                        full_content += piece
                        yield {"type": "token", "text": piece}
                    # tool_calls pode vir incrementalmente ou só no final
                    tcs = msg.get("tool_calls") or []
                    if tcs:
                        tool_calls = tcs  # último wins (Ollama costuma mandar no chunk final)
            except RuntimeError as e:
                yield {"type": "error", "message": str(e)}
                return
            except Exception as e:
                yield {"type": "error", "message": f"erro inesperado: {e}"}
                return

            if not tool_calls:
                # Resposta final do modelo
                self.memory.add_message("assistant", full_content)
                if not started:
                    # Nada foi gerado (modelo retornou vazio sem tool) — emite stub
                    yield {"type": "assistant_start"}
                    fallback = "[Senhor, não consegui formular uma resposta. Pode reformular?]"
                    for ch in fallback:
                        yield {"type": "token", "text": ch}
                    yield {"type": "assistant_end", "full_text": fallback}
                else:
                    yield {"type": "assistant_end", "full_text": full_content}
                return

            # Ollama gerou tool_calls — registra na memória e executa
            self.memory.add_message(
                "assistant",
                full_content,
                tool_calls=tool_calls,
            )

            for tc in tool_calls:
                fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
                name = fn.get("name", "")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                yield {"type": "tool_call", "name": name, "args": args}
                result = call_tool(name, args)
                yield {"type": "tool_result", "name": name, "result": result}
                self.memory.add_message("tool", result, name=name)

        warning = "[Limite de iterações de ferramentas atingido.]"
        yield {"type": "assistant_start"}
        for ch in warning:
            yield {"type": "token", "text": ch}
        yield {"type": "assistant_end", "full_text": warning}

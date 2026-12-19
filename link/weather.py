"""Clima pelo Open-Meteo (gratuito, sem chave, https://open-meteo.com).

Cidade padrão: a escolhida pelo usuário (no celular, por voz ou texto), guardada em
link_data/weather.json; sem ela, JARVIS_WEATHER_LAT, JARVIS_WEATHER_LON e
JARVIS_WEATHER_NAME. Qualquer outra cidade pode ser consultada por pergunta.
Só saem do PC o nome da cidade pesquisada e as coordenadas dela; nada do usuário
além disso. Cache de 20 min por cidade para todos os clientes.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any, Callable

URL = "https://api.open-meteo.com/v1/forecast"
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
MAX_CITY = 80

# Códigos WMO usados pelo Open-Meteo.
WMO = {
    0: "céu limpo", 1: "predomínio de sol", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina com geada", 51: "garoa fraca", 53: "garoa", 55: "garoa forte",
    56: "garoa congelante", 57: "garoa congelante forte", 61: "chuva fraca", 63: "chuva", 65: "chuva forte",
    66: "chuva congelante", 67: "chuva congelante forte", 71: "neve fraca", 73: "neve", 75: "neve forte",
    77: "grãos de neve", 80: "pancadas fracas", 81: "pancadas de chuva", 82: "pancadas fortes",
    85: "pancadas de neve", 86: "pancadas de neve fortes", 95: "trovoadas", 96: "trovoadas com granizo",
    99: "trovoadas com granizo forte",
}

Fetcher = Callable[[str, dict[str, Any]], dict[str, Any]]


def _default_fetch(url: str, params: dict[str, Any]) -> dict[str, Any]:
    import requests
    r = requests.get(url, params=params, timeout=6)
    r.raise_for_status()
    return r.json()


UFS = {
    "ac": "Acre", "al": "Alagoas", "ap": "Amapá", "am": "Amazonas", "ba": "Bahia", "ce": "Ceará",
    "df": "Distrito Federal", "es": "Espírito Santo", "go": "Goiás", "ma": "Maranhão", "mt": "Mato Grosso",
    "ms": "Mato Grosso do Sul", "mg": "Minas Gerais", "pa": "Pará", "pb": "Paraíba", "pr": "Paraná",
    "pe": "Pernambuco", "pi": "Piauí", "rj": "Rio de Janeiro", "rn": "Rio Grande do Norte",
    "rs": "Rio Grande do Sul", "ro": "Rondônia", "rr": "Roraima", "sc": "Santa Catarina",
    "sp": "São Paulo", "se": "Sergipe", "to": "Tocantins",
}
# Nomes falados que a busca não resolve sozinha.
ALIASES = {"nova york": "New York", "nova iorque": "New York", "rio": "Rio de Janeiro", "sampa": "São Paulo",
           "bh": "Belo Horizonte", "floripa": "Florianópolis", "poa": "Porto Alegre",
           "campina": "Campinas"}  # o reconhecedor de voz come o "s"; Campina Grande tem nome próprio
WEEKDAYS = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")


class CityNotFound(LookupError):
    pass


def fold(text: Any) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


def split_city(text: str) -> tuple[str, str]:
    """'Jundiaí, São Paulo' / 'Jundiaí - SP' / 'Jundiaí SP' -> (cidade, estado ou país)."""
    parts = [p.strip() for p in re.split(r"\s*[,/]\s*|\s+-\s+", text.strip()) if p.strip()]
    if not parts:
        return "", ""
    city, region = parts[0], ", ".join(parts[1:])
    if not region:
        m = re.match(r"^(.+?)\s+(?:n[oa]|em)\s+(?:estado\s+d[eoa]\s+)?(\S.*)$", city, re.I)
        words = city.split()
        if m and (fold(m.group(2)) in UFS or fold(m.group(2)) in map(fold, UFS.values())):
            city, region = m.group(1), m.group(2)
        elif len(words) > 1 and fold(words[-1]) in UFS:
            city, region = " ".join(words[:-1]), words[-1]
    return city, UFS.get(fold(region), region)


class WeatherService:
    MAX_CACHE = 32

    def __init__(self, fetch: Fetcher | None = None, ttl: float = 1200.0, path: Path | None = None,
                 on_change: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.fetch = fetch or _default_fetch
        self.ttl = ttl
        self.path = path
        self.on_change = on_change
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[float, float], tuple[float, dict[str, Any]]] = OrderedDict()
        self._cities: dict[str, tuple[float, float, str, str]] = {}
        self._home = self._load()

    # -- cidade padrão

    def _load(self) -> tuple[float, float, str] | None:
        if self.path is None:
            return None
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return self._valid(d["lat"], d["lon"], d.get("name", ""))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _valid(lat: Any, lon: Any, name: Any) -> tuple[float, float, str] | None:
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon, str(name or "")[:MAX_CITY]

    def config(self) -> tuple[float, float, str] | None:
        if self._home is not None:
            return self._home
        try:
            return self._valid(os.environ["JARVIS_WEATHER_LAT"], os.environ["JARVIS_WEATHER_LON"],
                               os.environ.get("JARVIS_WEATHER_NAME", ""))
        except (KeyError, ValueError):
            return None

    def set_city(self, text: str) -> dict[str, Any]:
        """Troca a cidade padrão e a guarda. Levanta CityNotFound ou erro de rede."""
        lat, lon, name, region = self.find(text)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"lat": lat, "lon": lon, "name": name, "region": region}, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        self._home = (lat, lon, name)
        out = {"place": name, "region": region}
        if self.on_change:
            self.on_change(out)
        return out

    # -- busca de cidades

    def find(self, text: str) -> tuple[float, float, str, str]:
        """(lat, lon, cidade, estado/país). Prefere nome igual, depois a mais populosa."""
        text = " ".join(str(text or "").split())[:MAX_CITY]
        key = fold(text)
        if key in self._cities:
            return self._cities[key]
        city, region = split_city(text)
        city = ALIASES.get(fold(city), city)
        if len(city) < 2:
            raise CityNotFound(text)
        raw = self.fetch(GEO_URL, {"name": city, "count": 20, "language": "pt", "format": "json"})
        rows = [r for r in raw.get("results") or [] if isinstance(r.get("latitude"), (int, float))]
        if region:
            want = fold(region)
            rows = [r for r in rows if want in (fold(r.get("admin1")), fold(r.get("country")), fold(r.get("country_code")))]
        if not rows:
            raise CityNotFound(text)

        def score(r: dict[str, Any]) -> float:
            return ((r.get("population") or 0) + (300_000 if fold(r.get("name")) == fold(city) else 0)
                    + (200_000 if r.get("country_code") == "BR" else 0)
                    + (100_000 if str(r.get("feature_code") or "").startswith("PPL") else 0))
        best = max(rows, key=score)
        where = best.get("admin1") if best.get("country_code") == "BR" else best.get("country")
        found = (float(best["latitude"]), float(best["longitude"]), str(best.get("name") or city)[:MAX_CITY],
                 str(where or "")[:MAX_CITY])
        if len(self._cities) >= 200:
            self._cities.clear()
        self._cities[key] = found
        return found

    # -- previsão

    def get(self) -> dict[str, Any]:
        cfg = self.config()
        if cfg is None:
            return {"ok": True, "configured": False, "message": "escolha a cidade do clima"}
        return self._forecast(*cfg)

    def lookup(self, city: str) -> dict[str, Any]:
        lat, lon, name, region = self.find(city)
        return {**self._forecast(lat, lon, name), "region": region}

    def _forecast(self, lat: float, lon: float, name: str) -> dict[str, Any]:
        with self._lock:
            key = (round(lat, 3), round(lon, 3))
            hit = self._cache.get(key)
            if hit is not None and time.monotonic() - hit[0] < (self.ttl if hit[1]["ok"] else min(self.ttl, 60.0)):
                self._cache.move_to_end(key)
                return hit[1]
            try:
                raw = self.fetch(URL, {
                    "latitude": lat, "longitude": lon, "timezone": "auto",
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                    "forecast_days": 7,
                })
                # lat/lon vão ao celular para ele consultar a mesma cidade com o PC desligado
                data = {**self._parse(raw, name), "lat": lat, "lon": lon}
            except Exception as e:  # noqa: BLE001
                stale = hit[1].get("stale", hit[1]) if hit else None
                data = {"ok": False, "configured": True, "message": f"clima indisponível: {type(e).__name__}",
                        "stale": stale}
            self._cache[key] = (time.monotonic(), data)
            self._cache.move_to_end(key)
            while len(self._cache) > self.MAX_CACHE:
                self._cache.popitem(last=False)
            return data

    @staticmethod
    def _parse(raw: dict[str, Any], name: str) -> dict[str, Any]:
        cur = raw.get("current") or {}
        daily = raw.get("daily") or {}
        days = []
        for i, day in enumerate(daily.get("time") or []):
            def at(key: str) -> Any:
                vals = daily.get(key) or []
                return vals[i] if i < len(vals) else None
            days.append({"date": day, "max_c": at("temperature_2m_max"), "min_c": at("temperature_2m_min"),
                         "rain_percent": at("precipitation_probability_max"),
                         "description": WMO.get(at("weather_code"))})
        return {
            "ok": True, "configured": True, "place": name or None, "provider": "open-meteo",
            "temperature_c": cur.get("temperature_2m"), "feels_like_c": cur.get("apparent_temperature"),
            "humidity_percent": cur.get("relative_humidity_2m"), "wind_kmh": cur.get("wind_speed_10m"),
            "is_day": bool(cur.get("is_day")) if cur.get("is_day") is not None else None,
            "description": WMO.get(cur.get("weather_code")), "code": cur.get("weather_code"),
            "days": days, "updated": round(time.time()),
        }

    def spoken(self, city: str = "", day: str = "") -> dict[str, Any]:
        """Resposta falada (`text`) e dados, para as ferramentas do assistente."""
        try:
            w = self.lookup(city) if city.strip() else self.get()
        except CityNotFound:
            return {"ok": False, "text": f"Não encontrei a cidade {city.strip()}."}
        except Exception:  # noqa: BLE001
            return {"ok": False, "text": "Não consegui consultar o clima agora."}
        if not w.get("configured"):
            return {"ok": False, "text": "Ainda não sei a sua cidade. Diga, por exemplo: muda o clima para Jundiaí, São Paulo."}
        if not w["ok"]:
            return {"ok": False, "text": "Não consegui consultar o clima agora."}
        return {"ok": True, "text": describe(w, day), "weather": w}


def day_index(days: list[dict[str, Any]], day: str) -> int | None:
    """Posição do dia pedido na previsão; None se não estiver nela."""
    d = fold(day)
    if not d or d in ("hoje", "agora", "today"):
        return 0
    if "depois de amanha" in d:
        return 2 if len(days) > 2 else None
    if "amanha" in d or d == "tomorrow":
        return 1 if len(days) > 1 else None
    if "fim de semana" in d:
        d = "sabado"
    for i, row in enumerate(days):
        try:
            when = date.fromisoformat(str(row.get("date")))
        except ValueError:
            continue
        if str(row.get("date")) == d or WEEKDAYS[when.weekday()] in d:
            return i
    return None


def describe(w: dict[str, Any], day: str = "") -> str:
    """Frase curta, sem símbolos: vai ser lida em voz alta."""
    def deg(v: Any) -> str:
        return f"{round(v)} {'grau' if abs(round(v)) == 1 else 'graus'}"
    place = w.get("place") or "sua cidade"
    region = w.get("region")
    where = f"{place}, {region}" if region and fold(region) != fold(place) else place
    days = w.get("days") or []
    i = day_index(days, day)
    if i is None:
        return f"Só tenho a previsão de {where} para os próximos {len(days)} dias."
    d = days[i] if i < len(days) else {}
    rain = f", com {round(d['rain_percent'])} por cento de chance de chuva" if d.get("rain_percent") is not None else ""
    span = f"mínima de {deg(d['min_c'])} e máxima de {deg(d['max_c'])}" if None not in (d.get("min_c"), d.get("max_c")) else ""
    if i == 0:
        now = f"faz {deg(w['temperature_c'])} agora" if w.get("temperature_c") is not None else "não tenho a temperatura de agora"
        sky = f", {w['description']}" if w.get("description") else ""
        return f"Em {where}, {now}{sky}." + (f" Hoje, {span}{rain}." if span else "")
    when = {1: "Amanhã", 2: "Depois de amanhã"}.get(i)
    if when is None:
        k = date.fromisoformat(d["date"]).weekday()
        when = ("Na segunda-feira", "Na terça-feira", "Na quarta-feira", "Na quinta-feira", "Na sexta-feira",
                "No sábado", "No domingo")[k]
    sky = f"{d['description']}, " if d.get("description") else ""
    return f"{when}, em {where}: {sky}{span}{rain}."


# -- pedidos em linguagem natural (sem LLM)

_TOPIC = re.compile(r"\b(previsao do tempo|previsao|clima|temperatura|chover|chovendo|chuva|quantos graus|"
                    r"faz(?:endo|er)? (?:muito )?(?:frio|calor|sol)|tempo)\b")
_NOT_WEATHER = re.compile(r"\b(cpu|gpu|processador|placa|computador|pc|notebook|celular|aparelho|disco|ssd|servidor|"
                          r"timer|alarme|quanto tempo|tempo (?:falta|real|de)|ha tempo|muito tempo|tempo todo|clima (?:politic|organizacion|economic|de trabalho)\w*)\b")
_ASK = re.compile(r"^(qual|quais|como|que|quanto|quantos|vai|ta|esta|sera|me (?:diz|diga|fala|fale)|diz|diga|fala|fale|"
                  r"mostra|ver|clima|previsao|temperatura|tempo|e o|e a|o clima|a previsao|a temperatura|em|no|na|"
                  r"amanha|hoje|ta chovendo|preciso)\b")
_SET = re.compile(r"^(?:mud\w+|troc\w+|alter\w+|defin\w+|coloc\w+|configur\w+|bot\w+|poe|ponha|deix\w+)\b.*?"
                  r"\b(?:clima|previsao(?: do tempo)?)\b.*?\b(?:para|pra|pro|em|como)\s+(.+)$")
_DAY = re.compile(r"\b(depois de amanha|amanha|hoje|agora|(?:n?es[st]e |no |do )?fim de semana|"
                  r"(?:na |no |da |do |nest[ea] |ess[ea] )?(?:proxim[oa] )?(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:[- ]feira)?)\b")
_FILL = re.compile(r"\b(por favor|jarvis|senhor|la fora|neste momento|nesse momento|aqui|ai|de manha|de tarde|de noite|a noite|a tarde)\b")
_PREP = re.compile(r"^(?:(?:a )?cidade (?:de|do|da)|em|no|na|nos|nas|de|do|da|para|pra|pro|la|o|a)\s+")
_PLACE = re.compile(r"\b(?:em|no|na|nos|nas|de|do|da|para|pra|pro)\s+(.+)$")
_HOME = {"", "mim", "gente", "casa", "minha cidade", "minha casa", "minha regiao", "tempo", "rua"}


def _blank(text: str, low: str, rx: re.Pattern[str]) -> tuple[str, str]:
    """Apaga os trechos nos dois textos, mantendo as posições iguais."""
    for m in rx.finditer(low):
        a, b = m.span()
        text, low = text[:a] + " " * (b - a) + text[b:], low[:a] + " " * (b - a) + low[b:]
    return text, low


def _clean_place(text: str, low: str) -> str:
    while True:
        cut = len(low) - len(low.lstrip(" ,"))
        text, low = text[cut:], low[cut:]
        m = _PREP.match(low)
        if not m:
            break
        text, low = text[m.end():], low[m.end():]
    out = " ".join(text.split()).strip(" ,")
    return "" if fold(out) in _HOME else out


def parse_request(raw: str) -> tuple[str, str, str] | None:
    """('get', cidade, dia) ou ('set', cidade, ''); None se não for sobre o clima.

    Cidade vazia = cidade padrão. Acentos e maiúsculas da cidade são preservados.
    """
    text = unicodedata.normalize("NFC", " ".join(str(raw).split())).rstrip("!?. ")
    text = re.sub(r"^(?:(?:ei|ok|oi) )?jarvis[,:]?\s+", "", text, flags=re.I)
    # um caractere por caractere: as posições valem nos dois textos
    low = "".join((unicodedata.normalize("NFD", c)[0].lower() or c)[:1] for c in text)
    if not text or len(text) > 160:
        return None
    m = _SET.search(low)
    if m:
        t, l = _blank(text[m.start(1):], low[m.start(1):], _DAY)
        t, l = _blank(t, l, _FILL)
        city = _clean_place(t, l)
        if city:
            return "set", city, ""
    if _NOT_WEATHER.search(low) or not _ASK.search(low):
        return None
    topic = _TOPIC.search(low)
    if not topic:
        return None
    if topic.group(1) == "tempo" and not re.search(
            r"\b(como|qual)\b.*\btempo\b|^(?:o )?tempo (?:em|no|na|hoje|amanha|agora)\b", low):
        return None
    d = _DAY.search(low)
    day = d.group(1) if d else ""
    text, low = _blank(text, low, _DAY)
    text, low = _blank(text, low, _FILL)
    tail_t, tail_l = text[topic.end():], low[topic.end():]
    m = _PLACE.search(tail_l)
    if m:
        city = _clean_place(tail_t[m.start(1):], tail_l[m.start(1):])
    else:
        head = re.match(r"^(?:e )?(?:em|no|na)\s+(.+?)\s*(?:,|\b(?:como|qual|vai|esta|ta)\b)", low[:topic.start()])
        rest = _clean_place(tail_t, tail_l)
        if head:
            city = _clean_place(text[head.start(1):head.end(1)], low[head.start(1):head.end(1)])
        elif topic.group(1) in ("clima", "previsao do tempo", "previsao", "temperatura") and rest and \
                not re.search(r"\b(que|vai|esta|ta|fazer|como|ser)\b", fold(rest)):
            city = rest
        else:
            city = ""
    return "get", city, day


# -- instância usada pelas ferramentas do assistente (a mesma do Link)

_shared: WeatherService | None = None


def use_shared(service: WeatherService) -> None:
    global _shared
    _shared = service


def shared() -> WeatherService:
    global _shared
    if _shared is None:
        root = Path(os.environ.get("JARVIS_LINK_DATA", str(Path(__file__).resolve().parent.parent / "link_data")))
        _shared = WeatherService(path=root / "weather.json")
    return _shared

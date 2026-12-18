"""Clima pelo Open-Meteo (gratuito, sem chave, https://open-meteo.com).

Desligado até ser configurado: JARVIS_WEATHER_LAT, JARVIS_WEATHER_LON e,
opcional, JARVIS_WEATHER_NAME. Só as coordenadas configuradas saem do PC; nada
do usuário além disso. Cache de 20 min para todos os clientes.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

URL = "https://api.open-meteo.com/v1/forecast"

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


class WeatherService:
    def __init__(self, fetch: Fetcher | None = None, ttl: float = 1200.0) -> None:
        self.fetch = fetch or _default_fetch
        self.ttl = ttl
        self._lock = threading.Lock()
        self._t = 0.0
        self._data: dict[str, Any] | None = None

    @staticmethod
    def config() -> tuple[float, float, str] | None:
        try:
            lat = float(os.environ["JARVIS_WEATHER_LAT"])
            lon = float(os.environ["JARVIS_WEATHER_LON"])
        except (KeyError, ValueError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon, os.environ.get("JARVIS_WEATHER_NAME", "")[:40]

    def get(self) -> dict[str, Any]:
        cfg = self.config()
        if cfg is None:
            return {"ok": True, "configured": False,
                    "message": "defina JARVIS_WEATHER_LAT e JARVIS_WEATHER_LON no PC"}
        with self._lock:
            if self._data is not None and time.monotonic() - self._t < self.ttl:
                return self._data
            lat, lon, name = cfg
            try:
                raw = self.fetch(URL, {
                    "latitude": lat, "longitude": lon, "timezone": "auto",
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                    "forecast_days": 3,
                })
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
                self._data = {
                    "ok": True, "configured": True, "place": name or None, "provider": "open-meteo",
                    "temperature_c": cur.get("temperature_2m"), "feels_like_c": cur.get("apparent_temperature"),
                    "humidity_percent": cur.get("relative_humidity_2m"), "wind_kmh": cur.get("wind_speed_10m"),
                    "is_day": bool(cur.get("is_day")) if cur.get("is_day") is not None else None,
                    "description": WMO.get(cur.get("weather_code")), "code": cur.get("weather_code"),
                    "days": days, "updated": round(time.time()),
                }
            except Exception as e:  # noqa: BLE001
                stale = self._data
                self._data = {"ok": False, "configured": True, "message": f"clima indisponível: {type(e).__name__}",
                              "stale": stale}
            self._t = time.monotonic()
            return self._data

"""Ponte dos agentes de código para o Development Center do JARVIS.

Claude Code (hook oficial; a entrada chega em JSON pelo stdin):
    python scripts/jarvis_dev_hook.py claude

Claude Code (linha de status oficial: traz o uso das cotas e do contexto):
    python scripts/jarvis_dev_hook.py statusline

Codex CLI (opção `notify` do config.toml; o JSON chega como último argumento):
    python scripts/jarvis_dev_hook.py codex '<json>'

Manda ao Core SÓ metadados: id da sessão (o Core guarda um resumo dele), nome
da pasta, evento, tipo de notificação, modelo e título. Nunca o prompt, a
resposta, comandos, caminhos completos ou tokens. Não bloqueia o agente: tempo
máximo de 2 s e sempre sai com código 0, mesmo se o JARVIS estiver desligado.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("JARVIS_LINK_DATA", str(ROOT / "link_data")))
PORT = int(os.environ.get("JARVIS_LINK_USB_PORT", "8775"))


def payload_claude(raw: dict) -> dict:
    return {
        "tool": "claude-code",
        "session_id": str(raw.get("session_id") or ""),
        "event": str(raw.get("hook_event_name") or ""),
        "notification_type": str(raw.get("notification_type") or ""),
        "project": Path(str(raw.get("cwd") or "")).name,
        "model": str(raw.get("model") or ""),
        "title": str(raw.get("session_title") or ""),
        "source": str(raw.get("source") or ""),
    }


def payload_statusline(raw: dict) -> dict:
    """Só números de uso. O texto impresso vira a linha de status do terminal."""
    limits, ctx = raw.get("rate_limits") or {}, raw.get("context_window") or {}
    return {
        "tool": "claude-code", "event": "StatusLine",
        "session_id": str(raw.get("session_id") or ""),
        "project": Path(str(raw.get("cwd") or "")).name,
        "model": str((raw.get("model") or {}).get("display_name") or ""),
        "title": str(raw.get("session_name") or ""),
        "usage": {"five_hour": limits.get("five_hour"), "seven_day": limits.get("seven_day"),
                  "context_percent": ctx.get("used_percentage"),
                  "cost_usd": (raw.get("cost") or {}).get("total_cost_usd")},
    }


def status_text(body: dict) -> str:
    u = body["usage"]
    parts = [body["model"] or "Claude"]
    for label, v in (("contexto", u["context_percent"]), ("5h", (u["five_hour"] or {}).get("used_percentage")),
                     ("7d", (u["seven_day"] or {}).get("used_percentage"))):
        if v is not None:
            parts.append(f"{label} {v:.0f}%")
    return " | ".join(parts)


def payload_codex(raw: dict) -> dict:
    return {
        "tool": "codex",
        "session_id": str(raw.get("thread-id") or raw.get("thread_id") or ""),
        "event": str(raw.get("type") or ""),
        "project": Path(str(raw.get("cwd") or "")).name,
    }


def send(body: dict) -> None:
    """HTTPS com pin: só fala com o certificado do próprio Core (link_data/link-cert.pem)."""
    key = (DATA / "dev_hook.key").read_text(encoding="utf-8").strip()
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert((DATA / "link-cert.pem").read_text(encoding="ascii"))).digest()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # a verificação é o pin abaixo
    conn = http.client.HTTPSConnection("127.0.0.1", PORT, context=ctx, timeout=2)
    conn.connect()
    if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).digest() != pin:
        conn.close()
        return  # outro programa na porta: a chave não sai daqui
    conn.request("POST", "/api/v1/dev/hook", body=json.dumps(body).encode("utf-8"),
                 headers={"Content-Type": "application/json", "X-JARVIS-Hook": key})
    conn.getresponse().read()
    conn.close()


def main(argv: list[str]) -> int:
    try:
        kind = argv[1] if len(argv) > 1 else "claude"
        if kind == "codex":
            raw = json.loads(argv[-1]) if len(argv) > 2 else {}
            body = payload_codex(raw)
        else:
            raw = json.loads(sys.stdin.read() or "{}")
            body = payload_statusline(raw) if kind == "statusline" else payload_claude(raw)
            if kind == "statusline":
                print(status_text(body), flush=True)
        if body["session_id"]:
            send({k: v for k, v in body.items() if v})
    except Exception:  # noqa: BLE001 - o agente nunca pode travar por causa do JARVIS
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

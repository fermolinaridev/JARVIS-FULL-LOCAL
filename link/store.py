"""Certificado TLS, dispositivos pareados, códigos de pareamento e auditoria.

Nada aqui guarda um token em claro: só o SHA-256 dele. O certificado é
autoassinado e o celular confia apenas na impressão digital (pinning) que
recebe no pareamento (QR) ou pelo adb.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCOPES = ("assistant", "actions", "telemetry")
DEFAULT_SCOPES = SCOPES
PAIRING_TTL_S = 120.0
PAIRING_MAX_ATTEMPTS = 5
MAX_DEVICES = 16
_NAME_RE = re.compile(r"[^\w .\-()]", re.UNICODE)


def restrict_dir(path: Path) -> None:
    """Deixa a pasta legível só pelo usuário atual (e pelo SYSTEM no Windows)."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".strip("\\")
            if not user:
                return
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F",
                 "/grant:r", "*S-1-5-18:(OI)(CI)F"],
                capture_output=True, timeout=15, creationflags=0x08000000,
            )
        else:
            os.chmod(path, 0o700)
    except (OSError, subprocess.SubprocessError):
        pass  # sem ACL restrita a pasta ainda funciona; o status avisa


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# --- Certificado -------------------------------------------------------------

def ensure_certificate(data_dir: Path) -> tuple[Path, Path, str]:
    """(cert.pem, key.pem, sha256 hex do DER). Cria na primeira vez."""
    cert_path, key_path = data_dir / "link-cert.pem", data_dir / "link-key.pem"
    if not (cert_path.is_file() and key_path.is_file()):
        _create_certificate(cert_path, key_path)
    return cert_path, key_path, fingerprint_of(cert_path)


def fingerprint_of(cert_path: Path) -> str:
    import ssl
    der = ssl.PEM_cert_to_DER_cert(cert_path.read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


def _create_certificate(cert_path: Path, key_path: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Core")])
    now = _dt.datetime.now(_dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(days=1))
        .not_valid_after(now + _dt.timedelta(days=365 * 20))  # identidade = pin, não validade
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key_pem)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


# --- Dispositivos -------------------------------------------------------------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class Device:
    id: str
    name: str
    token_sha256: str
    scopes: list[str]
    created_at: str
    last_seen: float = 0.0
    last_transport: str = ""

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "scopes": list(self.scopes),
                "created_at": self.created_at, "last_seen": self.last_seen or None,
                "last_transport": self.last_transport or None}


class DeviceStore:
    """devices.json com escrita atômica. Revogar apaga o dispositivo."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._devices: dict[str, Device] = {}
        self._saved_at = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for d in raw.get("devices", []):
                dev = Device(**{k: d[k] for k in Device.__dataclass_fields__ if k in d})
                if re.fullmatch(r"[0-9a-f]{64}", dev.token_sha256):
                    dev.scopes = [s for s in dev.scopes if s in SCOPES]
                    self._devices[dev.id] = dev
        except (OSError, ValueError, TypeError, KeyError):
            # Arquivo corrompido: não sobrescreve (preserva para análise); ninguém autentica.
            self._broken = True
            return

    def _save(self) -> None:
        if getattr(self, "_broken", False):
            return
        atomic_write(self.path, json.dumps(
            {"version": 1, "devices": [asdict(d) for d in self._devices.values()]},
            ensure_ascii=False, indent=2))
        self._saved_at = time.time()

    def add(self, name: str, scopes: list[str]) -> tuple[Device, str]:
        token = secrets.token_urlsafe(32)
        with self._lock:
            if len(self._devices) >= MAX_DEVICES:
                raise ValueError("limite de dispositivos pareados atingido")
            dev = Device(
                id="dev_" + secrets.token_hex(6),
                name=_NAME_RE.sub("", name).strip()[:40] or "dispositivo",
                token_sha256=_hash(token),
                scopes=[s for s in SCOPES if s in scopes],
                created_at=_dt.datetime.now().isoformat(timespec="seconds"),
            )
            self._devices[dev.id] = dev
            self._save()
        return dev, token

    def authenticate(self, token: str | None) -> Device | None:
        if not token or len(token) > 200:
            return None
        h = _hash(token)
        found = None
        with self._lock:
            for dev in self._devices.values():  # compara todos: tempo constante
                if hmac.compare_digest(dev.token_sha256, h):
                    found = dev
        return found

    def get(self, device_id: str) -> Device | None:
        with self._lock:
            return self._devices.get(device_id)

    def touch(self, dev: Device, transport: str) -> None:
        with self._lock:
            dev.last_seen = round(time.time(), 1)
            changed = dev.last_transport != transport
            dev.last_transport = transport
            if changed or time.time() - self._saved_at > 300:
                self._save()

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            if self._devices.pop(device_id, None) is None:
                return False
            self._save()
            return True

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [d.public() for d in self._devices.values()]


# --- Pareamento ----------------------------------------------------------------

@dataclass
class _Window:
    code: str
    scopes: list[str]
    expires_at: float
    attempts: int = 0


class Pairing:
    """Uma janela de pareamento por vez, aberta no HUD do PC.

    O código tem 8 dígitos, vale 2 minutos e morre após 5 tentativas erradas ou
    um pareamento bem-sucedido. O código sozinho não protege contra quem se passa
    pelo PC: o celular precisa também do pin do certificado, que vem no QR.
    """

    def __init__(self, store: DeviceStore, ttl: float = PAIRING_TTL_S) -> None:
        self.store = store
        self.ttl = ttl
        self._lock = threading.Lock()
        self._window: _Window | None = None

    def start(self, scopes: list[str] | None = None) -> dict[str, Any]:
        scopes = [s for s in (scopes or DEFAULT_SCOPES) if s in SCOPES] or list(DEFAULT_SCOPES)
        code = f"{secrets.randbelow(10 ** 8):08d}"
        with self._lock:
            self._window = _Window(code, scopes, time.monotonic() + self.ttl)
        return {"code": code, "expires_in": int(self.ttl), "scopes": scopes}

    def active(self) -> dict[str, Any] | None:
        with self._lock:
            w = self._window
            if w and time.monotonic() < w.expires_at:
                return {"expires_in": round(w.expires_at - time.monotonic()), "scopes": w.scopes}
            return None

    def cancel(self) -> None:
        with self._lock:
            self._window = None

    def claim(self, code: str, name: str) -> tuple[Device, str] | str:
        """Devolve (dispositivo, token) ou o motivo da recusa."""
        with self._lock:
            w = self._window
            if w is None or time.monotonic() >= w.expires_at:
                self._window = None
                return "nenhum pareamento aberto no PC"
            if not hmac.compare_digest(str(code).encode(), w.code.encode()):
                w.attempts += 1
                if w.attempts >= PAIRING_MAX_ATTEMPTS:
                    self._window = None
                    return "código errado; pareamento cancelado"
                return "código errado"
            self._window = None
            scopes = w.scopes
        return self.store.add(name, scopes)


# --- Auditoria -------------------------------------------------------------------

class AuditLog:
    """JSONL de eventos de segurança. Nunca recebe tokens nem conteúdo de conversa."""

    MAX_BYTES = 1_000_000

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def write(self, event: str, **fields: Any) -> None:
        line = json.dumps({"ts": _dt.datetime.now().isoformat(timespec="seconds"), "event": event, **fields},
                          ensure_ascii=False, default=str)
        with self._lock:
            try:
                if self.path.is_file() and self.path.stat().st_size > self.MAX_BYTES:
                    os.replace(self.path, self.path.with_suffix(".log.1"))
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass


@dataclass
class TokenBucket:
    rate: float
    burst: float
    tokens: float = field(default=-1.0)
    at: float = field(default_factory=time.monotonic)

    def take(self, n: float = 1.0) -> bool:
        now = time.monotonic()
        if self.tokens < 0:
            self.tokens = self.burst
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens >= n:
            self.tokens -= n
            return True
        return False

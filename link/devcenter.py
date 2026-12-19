"""Development Center (fase 7): repositórios, CI e sessões de agentes de código.

Só interfaces autorizadas e documentadas:
- `git` (somente leitura) nos repositórios configurados (JARVIS_DEV_REPOS, separados
  por ";"; padrão: este projeto).
- `gh` (GitHub CLI oficial), se instalado e autenticado pelo próprio usuário: PR do
  branch atual e o último workflow. O token fica no `gh`; nunca passa pelo JARVIS.
- Hooks oficiais do Claude Code e o `notify` do Codex CLI chamam
  `scripts/jarvis_dev_hook.py`, que manda ao Core só metadados (id curto da sessão,
  pasta, evento, modelo). Nunca prompts, respostas, comandos ou tokens.

O JARVIS não aprova nada pelos agentes: pedido de permissão vira aviso no celular
e a decisão continua no PC.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
Runner = Callable[[list[str], float], tuple[int, str]]

AGENT_TTL_S = 2 * 3600
EVENT_STATES = {
    "SessionStart": "working", "UserPromptSubmit": "working", "PreToolUse": "working",
    "Stop": "idle", "SubagentStop": "working", "SessionEnd": "ended",
    "agent-turn-complete": "idle",
}


def _run(args: list[str], timeout: float) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=flags)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def repo_paths() -> list[Path]:
    raw = os.environ.get("JARVIS_DEV_REPOS", "").strip()
    paths = [Path(p.strip()) for p in raw.split(";") if p.strip()] if raw else [ROOT]
    return [p for p in paths if (p / ".git").exists()][:8]


def parse_status_header(line: str) -> dict[str, Any]:
    """'## main...origin/main [ahead 1, behind 2]' → branch, upstream, ahead, behind."""
    out: dict[str, Any] = {"branch": None, "upstream": None, "ahead": 0, "behind": 0}
    if not line.startswith("## "):
        return out
    body = line[3:]
    extra = ""
    if " [" in body:
        body, extra = body.split(" [", 1)
    if body.startswith("No commits yet on "):
        out["branch"] = body[len("No commits yet on "):]
        return out
    if "..." in body:
        out["branch"], out["upstream"] = body.split("...", 1)
    else:
        out["branch"] = body
    for part in extra.rstrip("]").split(","):
        part = part.strip()
        if part.startswith("ahead "):
            out["ahead"] = int(part[6:])
        elif part.startswith("behind "):
            out["behind"] = int(part[7:])
    return out


def _num(v: Any, top: float) -> float | None:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= top
    return round(float(v), 2) if ok else None


def clean_usage(raw: dict[str, Any]) -> dict[str, Any]:
    """Só números dentro de faixas plausíveis; o resto é descartado."""
    windows = []
    for name in ("five_hour", "seven_day"):
        w = raw.get(name)
        used = _num(w.get("used_percentage"), 100) if isinstance(w, dict) else None
        if used is not None:
            windows.append({"name": name, "used_percent": used, "resets_at": _num(w.get("resets_at"), 1e11)})
    return {"windows": windows, "context_percent": _num(raw.get("context_percent"), 100),
            "cost_usd": _num(raw.get("cost_usd"), 1e6)}


class DevCenter:
    def __init__(self, data_dir: Path | None, publish: Callable[[str, dict[str, Any]], None],
                 runner: Runner = _run, log: Callable[[str], None] = print) -> None:
        self.data_dir = data_dir
        self.publish = publish
        self.run = runner
        self.log = log
        self.git = shutil.which("git")
        self.gh = shutil.which("gh")
        self._lock = threading.Lock()
        self._repos: list[dict[str, Any]] = []
        self._repos_t = 0.0
        self._ci: dict[str, dict[str, Any]] = {}
        self._ci_t = 0.0
        self._ci_busy = False
        self.agents: dict[str, dict[str, Any]] = {}
        self.hook_key = ""
        self.quotas: dict[str, Any] | None = None

    # -- chave do hook (arquivo local, só o usuário lê)
    def ensure_hook_key(self) -> str:
        if not self.data_dir:
            self.hook_key = self.hook_key or secrets.token_urlsafe(24)
            return self.hook_key
        path = self.data_dir / "dev_hook.key"
        if path.is_file():
            self.hook_key = path.read_text(encoding="utf-8").strip()
        if len(self.hook_key) < 24:
            self.hook_key = secrets.token_urlsafe(24)
            path.write_text(self.hook_key, encoding="utf-8")
        return self.hook_key

    def hook_ok(self, key: str | None) -> bool:
        return bool(self.hook_key) and bool(key) and secrets.compare_digest(key, self.hook_key)

    # -- git
    def _repo(self, path: Path) -> dict[str, Any]:
        info: dict[str, Any] = {"name": path.name, "path": str(path), "ok": False}
        code, out = self.run([self.git or "git", "-C", str(path), "status", "--porcelain=v1", "-b"], 5)
        if code != 0:
            info["error"] = "git status falhou"
            return info
        lines = out.splitlines()
        info.update(parse_status_header(lines[0] if lines else ""))
        info["changed_files"] = sum(1 for ln in lines[1:] if ln.strip())
        code, out = self.run([self.git or "git", "-C", str(path), "log", "-5", "--format=%h%x1f%s%x1f%cr%x1f%an"], 5)
        commits = []
        for ln in out.splitlines() if code == 0 else []:
            parts = ln.split("\x1f")
            if len(parts) == 4:
                commits.append({"hash": parts[0], "subject": parts[1][:100], "when": parts[2], "author": parts[3][:40]})
        info["commits"] = commits
        info["ok"] = True
        return info

    def repos(self) -> list[dict[str, Any]]:
        with self._lock:
            if time.monotonic() - self._repos_t < 15 and self._repos_t:
                return self._repos
        data = [self._repo(p) for p in repo_paths()] if self.git else []
        with self._lock:
            self._repos, self._repos_t = data, time.monotonic()
        self._refresh_ci_async(data)
        return data

    # -- GitHub (gh), em segundo plano: pode levar segundos
    def _refresh_ci_async(self, repos: list[dict[str, Any]]) -> None:
        if not self.gh or self._ci_busy or time.monotonic() - self._ci_t < 60:
            return
        self._ci_busy = True

        def work() -> None:
            try:
                out: dict[str, dict[str, Any]] = {}
                for r in repos:
                    if not r.get("ok") or not r.get("branch"):
                        continue
                    out[r["path"]] = self._ci_for(r["path"], r["branch"])
                with self._lock:
                    self._ci, self._ci_t = out, time.monotonic()
            finally:
                self._ci_busy = False
        threading.Thread(target=work, daemon=True, name="DevCI").start()

    def _ci_for(self, path: str, branch: str) -> dict[str, Any]:
        ci: dict[str, Any] = {"pr": None, "run": None}
        remote = self._remote(path)
        if not remote or not self.gh:
            return ci
        code, out = self.run([self.gh, "pr", "view", branch, "-R", remote,
                              "--json", "number,title,state,reviewDecision,isDraft,url"], 10)
        if code == 0:
            try:
                pr = json.loads(out)
                ci["pr"] = {k: pr.get(k) for k in ("number", "title", "state", "reviewDecision", "isDraft", "url")}
            except ValueError:
                pass
        code, out = self.run([self.gh, "run", "list", "-R", remote, "--branch", branch, "--limit", "1",
                              "--json", "status,conclusion,workflowName,createdAt,displayTitle"], 10)
        if code == 0:
            try:
                runs = json.loads(out)
                ci["run"] = runs[0] if runs else None
            except ValueError:
                pass
        return ci

    def _remote(self, path: str) -> str | None:
        code, out = self.run([self.git or "git", "-C", path, "remote", "get-url", "origin"], 3)
        url = out.strip()
        if code != 0 or "github.com" not in url:
            return None
        tail = url.split("github.com", 1)[1].lstrip(":/")
        return tail[:-4] if tail.endswith(".git") else tail

    # -- agentes (pelos hooks)
    def hook(self, payload: dict[str, Any]) -> dict[str, Any]:
        tool = payload.get("tool")
        if tool not in ("claude-code", "codex"):
            raise ValueError("tool deve ser claude-code ou codex")
        sid_raw = str(payload.get("session_id") or "")[:200]
        if not sid_raw:
            raise ValueError("session_id ausente")
        sid = hashlib.sha256(sid_raw.encode()).hexdigest()[:10]  # id curto, não o real
        event = str(payload.get("event") or "")[:40]
        ntype = str(payload.get("notification_type") or "")[:40]
        now = time.time()
        with self._lock:
            a = self.agents.get(sid) or {"id": sid, "tool": tool, "started": now, "model": None}
            a["project"] = str(payload.get("project") or a.get("project") or "")[:60]
            if payload.get("model"):
                a["model"] = str(payload["model"])[:60]
            if payload.get("title"):
                a["title"] = str(payload["title"])[:80]
            state = EVENT_STATES.get(event, a.get("state", "working"))
            attention = None
            if event == "Notification":
                if ntype == "permission_prompt":
                    state, attention = "waiting_permission", "permissão"
                elif ntype in ("idle_prompt", "elicitation_dialog"):
                    state, attention = "waiting_input", "resposta"
            a.update(state=state, last_event=event, notification_type=ntype or None, updated=now)
            if event == "SessionStart" and payload.get("source") in ("startup", "clear"):
                a["started"] = now
            if isinstance(payload.get("usage"), dict):
                usage = clean_usage(payload["usage"])
                a.update({k: usage[k] for k in ("context_percent", "cost_usd") if usage[k] is not None})
                if usage["windows"]:
                    self.quotas = {"tool": tool, "updated": now, "windows": usage["windows"]}
            self.agents[sid] = a
            for k in [k for k, v in self.agents.items() if now - v["updated"] > AGENT_TTL_S or v["state"] == "ended"
                      and now - v["updated"] > 300]:
                self.agents.pop(k, None)
            snap = dict(a)
        self.publish("dev.agent", snap)
        if attention:
            self.publish("dev.attention", {"agent": snap, "reason": attention})
        return snap

    def quota_snapshot(self) -> dict[str, Any] | None:
        """Janela que já renovou sai da lista: o número antigo deixou de valer."""
        with self._lock:
            q = self.quotas
        if not q:
            return None
        live = [w for w in q["windows"] if not w["resets_at"] or w["resets_at"] > time.time()]
        return {**q, "windows": live} if live else None

    def agent_list(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            out = []
            for a in self.agents.values():
                b = dict(a)
                b["runtime_s"] = round(now - a["started"])
                b["idle_s"] = round(now - a["updated"])
                out.append(b)
        return sorted(out, key=lambda x: -x["updated"])

    def snapshot(self) -> dict[str, Any]:
        repos = self.repos()
        with self._lock:
            ci = dict(self._ci)
        for r in repos:
            r["ci"] = ci.get(r["path"])
        return {
            "ok": True, "repos": repos, "agents": self.agent_list(),
            "sources": {"git": bool(self.git), "gh": bool(self.gh),
                        "hooks": "configure scripts/jarvis_dev_hook.py (docs/DEV_CENTER.md)"},
            # Só o que o Claude Code entrega à linha de status (oficial). Codex: sem interface local.
            "quotas": self.quota_snapshot(),
        }

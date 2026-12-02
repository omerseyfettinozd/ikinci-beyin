#!/usr/bin/env python3
"""Translate Antigravity hook events to the canonical Avenox Beyin engine."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Sequence

sys.dont_write_bytecode = True
import _portalock
import flush
import flush_health
import receipt


SCRIPT_DIR = Path(__file__).resolve().parent
VAULT_ROOT = SCRIPT_DIR.parent.parent
STATE_DIR = SCRIPT_DIR / ".state"


def _read_payload(stream: Any = sys.stdin) -> dict[str, Any]:
    payload = json.load(stream)
    if not isinstance(payload, dict):
        raise ValueError("hook-input-not-object")
    return payload


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _session_start_command(project_dir: Path | None = None) -> list[str]:
    base = project_dir if project_dir is not None else VAULT_ROOT
    if os.name == "nt":
        return [
            "pwsh.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(base / ".claude" / "hooks" / "session-start.ps1"),
        ]
    return [str(base / ".claude" / "hooks" / "session-start.sh")]


def _conversation_key(conversation_id: str) -> str:
    return hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()


def _start_state_path(conversation_id: str) -> Path:
    return STATE_DIR / f"antigravity-start-{_conversation_key(conversation_id)}.json"


def _sweep_stale_states(now: float | None = None) -> None:
    current = now if now is not None else time.time()
    json_cutoff = current - (3 * 24 * 60 * 60)
    for pattern in ("antigravity-start-*.json", "antigravity-*.json", "flush-*.json"):
        for candidate in STATE_DIR.glob(pattern):
            try:
                if not candidate.is_symlink() and candidate.stat().st_mtime < json_cutoff:
                    candidate.unlink()
            except (FileNotFoundError, OSError):
                pass
    lock_age = 3600.0 if now is None else max(0.0, time.time() - (now - 3600.0))
    _portalock.sweep_dir_locks(STATE_DIR, older_than_seconds=lock_age)


_AGY_ADLARI = {"agy", "antigravity"}
_PRINT_BAYRAKLARI = {"-p", "--print"}


def _cmdline(pid: int, proc: Path) -> list[str]:
    try:
        ham = (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [p.decode("utf-8", "replace") for p in ham.split(b"\0") if p]


def _ppid(pid: int, proc: Path) -> int:
    try:
        for satir in (proc / str(pid) / "status").read_text(encoding="utf-8").splitlines():
            if satir.startswith("PPid:"):
                return int(satir.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def headless_agent(pid: int | None = None, proc: Path = Path("/proc"), derinlik: int = 12) -> bool:
    """Bu kanca başsız bir ajan çağrısından mı (`agy -p ...`) geliyor?

    Başka bir ajanın devrettiği otomatik Gemini/agy işleri kullanıcı oturumu
    değildir; özetlenip günlüğe ve kuyruğa yazılmamalı. Süreç zincirinde
    adı agy/antigravity olup -p/--print alan bir ata aranır.
    """
    pid = os.getpid() if pid is None else pid
    for _ in range(derinlik):
        if pid <= 1:
            return False
        argv = _cmdline(pid, proc)
        if argv:
            # node/electron sarmalayıcılarında ad ikinci argümanda olabilir
            adlar = {Path(a).name for a in argv[:2]}
            if adlar & _AGY_ADLARI and _PRINT_BAYRAKLARI & set(argv[1:]):
                return True
        pid = _ppid(pid, proc)
    return False


def _automated() -> bool:
    return bool(os.environ.get("BEYIN_INVOKED_BY")) or headless_agent()


def _extract_workspace_hint(payload: dict[str, Any]) -> Path | None:
    candidates: list[str] = []
    for field in ("cwd", "workspacePath", "workspaceRoot", "workspace", "projectDir", "rootPath"):
        val = payload.get(field)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
    folders = payload.get("workspaceFolders")
    if isinstance(folders, list):
        for item in folders:
            if isinstance(item, str) and item.strip():
                candidates.append(item.strip())
            elif isinstance(item, dict):
                for sub in ("path", "uri"):
                    sval = item.get(sub)
                    if isinstance(sval, str) and sval.strip():
                        candidates.append(sval.removeprefix("file://").strip())
    for raw in candidates:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()
    return None


def _read_default_project_preference() -> str:
    pref_path = STATE_DIR / "preferences.json"
    if not pref_path.is_file():
        return ""
    try:
        data = json.loads(pref_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("default_project") or "").strip()


def _infer_project_from_workspace(hint: Path, vault_dir: Path) -> str:
    try:
        import project_registry
        resolved = project_registry.resolve(cwd=hint, vault=vault_dir)
        proj = resolved.get("project")
        if isinstance(proj, str) and proj.strip():
            return proj.strip()
    except Exception:
        pass
    try:
        import context_rules
        if hint != vault_dir:
            scope = context_rules.project_scope(hint.name, vault=vault_dir)
            if scope:
                return hint.name
    except Exception:
        pass
    return ""


def _read_git_head(project_dir: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_dir), "rev-parse", "--verify", "-q", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _record_session_start(conversation_id: str, project_dir: Path) -> None:
    key = _conversation_key(conversation_id)
    head = _read_git_head(project_dir)
    if head:
        _atomic_write_text(STATE_DIR / f"session_start_head.{key}", head + "\n")
    start_payload: dict[str, Any] = {"ts": int(time.time())}
    if head:
        start_payload["head"] = head
    _atomic_write_json(_start_state_path(conversation_id), start_payload)


def pre_invocation(
    payload: dict[str, Any],
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    if _automated():
        return {}
    if payload.get("invocationNum") != 0:
        return {}
    conversation_id = payload.get("conversationId")
    if not isinstance(conversation_id, str) or not conversation_id:
        return {}

    state_path = _start_state_path(conversation_id)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _sweep_stale_states()
    lock_path = _portalock.lock_path_for(state_path)
    with _portalock.open_exclusive(lock_path):
        if state_path.is_file():
            return {}

        hint = _extract_workspace_hint(payload)
        project_dir = VAULT_ROOT
        if hint is not None and (hint / ".claude" / "hooks" / "session-start.sh").is_file() and (hint / "🔮 850-Companion").is_dir():
            project_dir = hint

        translated = {
            "session_id": conversation_id,
            "cwd": str(hint or project_dir),
            "hook_event_name": "SessionStart",
            "source": "startup",
        }
        environment = os.environ.copy()
        environment["CLAUDE_PROJECT_DIR"] = str(project_dir)
        environment["BEYIN_MODEL_RUNNER"] = "antigravity"
        if not environment.get("AI_PROJECT") and not environment.get("PROJECT_NAME"):
            detected_project = _infer_project_from_workspace(hint, project_dir) if hint is not None else ""
            if not detected_project:
                detected_project = _read_default_project_preference()
            if detected_project:
                environment["AI_PROJECT"] = detected_project

        try:
            result = runner(
                _session_start_command(project_dir),
                input=json.dumps(translated, ensure_ascii=False),
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                cwd=project_dir,
                env=environment,
                timeout=12,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logging.error("Hook IPC error during session start: %s", exc, exc_info=True)
            return {}
        if result.returncode != 0:
            logging.error("Hook IPC command failed with code %d: %s", result.returncode, result.stderr)
            return {}
        if not result.stdout or not result.stdout.strip():
            _record_session_start(conversation_id, project_dir)
            return {}
        try:
            emitted = json.loads(result.stdout)
            context = emitted["hookSpecificOutput"]["additionalContext"]
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            logging.error("Failed to parse hook IPC output: %s", exc, exc_info=True)
            return {}
        if not isinstance(context, str) or not context:
            return {}
        _record_session_start(conversation_id, project_dir)
        return {"injectSteps": [{"ephemeralMessage": context}]}


def _is_subagent_transcript(turns: list[tuple[str, str]]) -> bool:
    """Detect if transcript belongs to an internal subagent/delegated worker turn rather than human user."""
    subagent_markers = (
        "<subagent_reminder>",
        "<original_task>",
        "<prior_attempt>",
        "<instructions>",
        "<identity>",
        "<user_rules>",
        "**task**:",
        "**additional context**:",
        "[hafıza: son oturum]",
        "hafıza protokolü zorunludur.",
    )
    for role, content in turns:
        lowered = content.lower()
        if any(marker in lowered for marker in subagent_markers):
            return True
    return False


def _latest_exchange(turns: list[tuple[str, str]]) -> list[tuple[str, str]]:
    for index in range(len(turns) - 1, -1, -1):
        if turns[index][0] == "user":
            return turns[index:]
    return []


def _turn_digest(turns: list[tuple[str, str]]) -> str:
    encoded = json.dumps(turns, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _conversation_state_path(conversation_id: str) -> Path:
    key = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()
    return STATE_DIR / f"antigravity-{key}.json"


def _flush_state_path(session_id: str) -> Path:
    key = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return STATE_DIR / f"flush-{key}.json"


def _read_session_start_meta(conversation_id: str, conv_state: dict[str, Any]) -> tuple[float, str | None]:
    key = _conversation_key(conversation_id)
    start_ts = 0.0
    start_head: str | None = None

    start_state_path = _start_state_path(conversation_id)
    start_data: dict[str, Any] = {}
    if start_state_path.is_file():
        try:
            loaded = json.loads(start_state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                start_data = loaded
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    if isinstance(conv_state, dict) and isinstance(conv_state.get("last_receipt_ts"), (int, float)):
        start_ts = float(conv_state["last_receipt_ts"])
    elif isinstance(start_data.get("ts"), (int, float)):
        start_ts = float(start_data["ts"])
    else:
        time_file = STATE_DIR / f"session_start_time.{key}"
        if time_file.is_file():
            try:
                start_ts = float(time_file.read_text(encoding="utf-8").strip().splitlines()[0])
            except (OSError, ValueError, IndexError):
                start_ts = 0.0

    head_file = STATE_DIR / f"session_start_head.{key}"
    if head_file.is_file():
        try:
            raw_head = head_file.read_text(encoding="utf-8").strip().splitlines()[0].strip()
            if raw_head:
                start_head = raw_head
        except (OSError, IndexError):
            pass
    if not start_head and isinstance(start_data.get("head"), str) and start_data["head"].strip():
        start_head = start_data["head"].strip()
    return start_ts, start_head


def _advance_session_head(conversation_id: str, current_head: str) -> None:
    if not current_head:
        return
    key = _conversation_key(conversation_id)
    _atomic_write_text(STATE_DIR / f"session_start_head.{key}", current_head + "\n")
    start_state_path = _start_state_path(conversation_id)
    if start_state_path.is_file():
        try:
            loaded = json.loads(start_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            loaded = {}
        start_data = loaded if isinstance(loaded, dict) else {}
        start_data["head"] = current_head
        _atomic_write_json(start_state_path, start_data)


def _record_receipt(conversation_id: str, conv_state: dict[str, Any]) -> float | None:
    start_ts, start_head = _read_session_start_meta(conversation_id, conv_state)
    if start_ts <= 0:
        return None
    now_ts = time.time()
    m = receipt.olustur(VAULT_ROOT, start_ts, start_head, f"ag-{conversation_id}", bitis=now_ts)
    if m is not None:
        receipt.kaydet(VAULT_ROOT, m, STATE_DIR)
        receipt.devir_uyarisi_yaz(STATE_DIR, m)
        current_head = _read_git_head(VAULT_ROOT)
        if current_head:
            _advance_session_head(conversation_id, current_head)
    return now_ts


def _run_worker(payload: dict[str, Any]) -> None:
    if _automated() or flush.headless_claude(os.environ):
        return
    conversation_id = payload.get("conversationId")
    transcript_value = payload.get("transcriptPath")
    if not isinstance(conversation_id, str) or not conversation_id:
        return
    if not isinstance(transcript_value, str) or not transcript_value:
        return
    transcript = Path(transcript_value).expanduser()
    try:
        if transcript.is_symlink() or not transcript.is_file():
            return
        turns = _latest_exchange(flush.read_transcript(transcript))
    except (OSError, ValueError, json.JSONDecodeError):
        return
    if not turns or _is_subagent_transcript(turns):
        return

    digest = _turn_digest(turns)
    session_id = f"antigravity:{conversation_id}:{digest}"
    state_path = _conversation_state_path(conversation_id)
    lock_path = _portalock.lock_path_for(state_path)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with _portalock.open_exclusive(lock_path):
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        if state.get("last_turn_digest") == digest:
            return

        transcript_fd, transcript_name = tempfile.mkstemp(
            dir=STATE_DIR, prefix="antigravity-turn-", suffix=".jsonl"
        )
        hook_fd, hook_name = tempfile.mkstemp(
            dir=STATE_DIR, prefix="hookin-antigravity-", suffix=".json"
        )
        os.close(transcript_fd)
        os.close(hook_fd)
        turn_path = Path(transcript_name)
        hook_path = Path(hook_name)
        try:
            with turn_path.open("w", encoding="utf-8") as handle:
                for role, content in turns:
                    if role == "user":
                        content = flush.strip_tag_noise(content)
                    handle.write(
                        json.dumps(
                            {"role": role, "content": content},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            _atomic_write_json(
                hook_path,
                {
                    "session_id": session_id,
                    "transcript_path": str(turn_path),
                    "hook_event_name": "SessionEnd",
                    "source": "antigravity-stop",
                },
            )
            environment = os.environ.copy()
            environment.pop("BEYIN_INVOKED_BY", None)
            environment["BEYIN_MODEL_RUNNER"] = "antigravity"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "flush.py"),
                    "--hook-input",
                    str(hook_path),
                    "--reason",
                    "sessionend",
                ],
                cwd=VAULT_ROOT,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=flush_health.FLUSH_BUDGET,
                check=False,
            )
            if result.returncode != 0:
                err_msg = result.stderr.decode("utf-8", errors="replace") if result.stderr else ""
                logging.error("Flush worker failed with returncode %d: %s", result.returncode, err_msg)

            receipt_ts: float | None = None
            if result.returncode == 0:
                try:
                    receipt_ts = _record_receipt(conversation_id, state)
                except Exception as exc:
                    logging.error("Hook worker receipt error: %s", exc, exc_info=True)

            try:
                flush_state = json.loads(
                    _flush_state_path(session_id).read_text(encoding="utf-8")
                )
            except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError):
                flush_state = {}
            if isinstance(flush_state, dict) and flush_state.get("status") == "ok":
                new_state: dict[str, Any] = {"last_turn_digest": digest, "ts": int(time.time())}
                if receipt_ts is not None:
                    new_state["last_receipt_ts"] = receipt_ts
                elif isinstance(state.get("last_receipt_ts"), (int, float)):
                    new_state["last_receipt_ts"] = state["last_receipt_ts"]
                _atomic_write_json(state_path, new_state)
        except (OSError, subprocess.TimeoutExpired) as exc:
            logging.error("Hook worker flush error: %s", exc, exc_info=True)
        finally:
            for temporary in (turn_path, hook_path):
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass


def _spawn_worker(payload: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    descriptor, payload_name = tempfile.mkstemp(
        dir=STATE_DIR, prefix="antigravity-stop-", suffix=".json"
    )
    os.close(descriptor)
    payload_path = Path(payload_name)
    _atomic_write_json(payload_path, payload)
    command = [sys.executable, str(Path(__file__).resolve()), "worker", "--hook-input", str(payload_path)]
    kwargs = _portalock.detached_kwargs()
    try:
        subprocess.Popen(
            command,
            cwd=VAULT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **kwargs,
        )
    except OSError:
        try:
            payload_path.unlink()
        except FileNotFoundError:
            pass


def stop(payload: dict[str, Any]) -> dict[str, str]:
    if not _automated() and payload.get("fullyIdle") is True:
        _spawn_worker(payload)
    return {"decision": "stop"}


def _worker_from_path(path: Path) -> int:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            _run_worker(payload)
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pre-invocation", "stop", "worker"))
    parser.add_argument("--hook-input", type=Path)
    args = parser.parse_args(argv)
    if args.action == "worker":
        if args.hook_input is not None:
            return _worker_from_path(args.hook_input)
        return 0
    try:
        payload = _read_payload()
        output = pre_invocation(payload) if args.action == "pre-invocation" else stop(payload)
    except (OSError, ValueError, json.JSONDecodeError):
        output = {} if args.action == "pre-invocation" else {"decision": "stop"}
    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

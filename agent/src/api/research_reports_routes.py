"""Research report archive routes.

Agent runs write their long-form output (``巴菲特Checklist-小商品城.md`` and
friends) into ``RUNS_DIR/<run_id>/`` — next to ``req.json`` and ``state.json``.
Nothing in the HTTP surface exposed those files, so a report referenced from the
chat transcript (``完整报告已存至 xxx.md``) was unreachable from the browser.

These routes turn that directory convention into a first-class resource:

* ``GET /research-reports``                 -> list recent reports (metadata only)
* ``GET /research-reports/{run_id}/{name}`` -> one report with full content

Metadata is derived from the file itself (first H1, size, mtime) plus the run's
``req.json`` (which carries the prompt and the originating ``session_id``), so
the frontend can group reports by skill and link back to the conversation.

Registered by ``agent/api_server.py`` via ``register_research_reports_routes``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Depends, FastAPI, HTTPException, Query, status


# Report files sit in the run root or in ``artifacts/``; anything else in a run
# directory is machinery (code, logs, csv payloads).
_REPORT_SUFFIXES: Tuple[str, ...] = (".md", ".markdown", ".txt")
_REPORT_SUBDIRS: Tuple[str, ...] = ("", "artifacts")
_SKIP_STEMS = frozenset({"run_card", "readme", "index"})

# ``load_skill("investment-checklist")`` is how the web UI seeds a session.
_SKILL_RE = re.compile(r"""load_skill\(\s*["']([A-Za-z0-9._-]+)["']""", re.IGNORECASE)
# Scheduled jobs phrase the same intent in prose: 「使用技能 star50-warning …」.
_SKILL_HINT_RE = re.compile(r"""(?:使用技能|调用技能|用技能)\s*[`"']?([A-Za-z0-9._-]+)""", re.IGNORECASE)
# Reports open with "# Title" on disk but chat replies often start at "##".
_H1_RE = re.compile(r"^#{1,2}\s+(.+?)\s*$", re.MULTILINE)
# Section numbering ("## 八、一句话总结") is not a document title; some chat
# replies open straight into the outline, so those headings fall through.
_ORDINAL_HEADING_RE = re.compile(r"^[一二三四五六七八九十]+\s*[、.．]")

# Scheduled research runs through a session titled ``scheduled-research:<job_id>``
# and only ever replies in chat — nothing is written to disk. Those replies are
# real reports, so the archive reads them back from the session runtime.
_SCHEDULED_TITLE_PREFIX = "scheduled-research:"
# Newer runs also archive the reply as a run directory (``scheduled_<ts>_<job>``).
# Those keep ``source="run"`` (the file is what gets read) but carry
# ``origin="scheduled"`` so the UI still buckets them under 定时任务.
_SCHEDULED_RUN_PREFIX = "scheduled_"
_MAX_SCHEDULED_SESSIONS = 120
# First meaningful sentence, used as the list preview.
_PREVIEW_LIMIT = 180
_HEAD_BYTES = 8192
# Probe files and scratch notes land in run dirs too; real reports are KBs.
_MIN_REPORT_BYTES = 200


def _iter_run_dirs(runs_dir: Path) -> List[Path]:
    """Return run directories, newest first (by directory mtime)."""
    if not runs_dir.exists():
        return []
    entries: List[Tuple[float, Path]] = []
    try:
        for entry in runs_dir.iterdir():
            if not entry.is_dir():
                continue
            try:
                entries.append((entry.stat().st_mtime, entry))
            except OSError:
                continue
    except OSError:
        return []
    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in entries]


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _read_head(path: Path, size: int) -> str:
    """Read at most ``_HEAD_BYTES`` so huge reports stay cheap to index."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(_HEAD_BYTES)
    except OSError:
        return ""


def _extract_title(head: str, fallback: str) -> str:
    for match in _H1_RE.finditer(head):
        title = re.sub(r"[*_`]", "", match.group(1)).strip()
        if not title or _ORDINAL_HEADING_RE.match(title):
            continue
        return title[:160]
    return fallback[:160]


def _extract_preview(head: str) -> str:
    """First prose paragraph, skipping headings/quotes/tables/fences."""
    in_fence = False
    for raw in head.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line:
            continue
        if line[0] in "#>|-*+=" or line.startswith("!["):
            continue
        text = re.sub(r"[*_`\[\]]", "", line)
        text = re.sub(r"\(([^)]*)\)", "", text).strip()
        if len(text) < 12:
            continue
        return text[:_PREVIEW_LIMIT]
    return ""


def _extract_skill(prompt: str) -> Optional[str]:
    """Skill id seeded by the web launcher (``load_skill("...")``)."""
    match = _SKILL_RE.search(prompt or "")
    if match:
        return match.group(1)
    hint = _SKILL_HINT_RE.search(prompt or "")
    return hint.group(1) if hint else None


def _build_report_meta(run_dir: Path, file_path: Path) -> Optional[Dict[str, Any]]:
    try:
        stat = file_path.stat()
    except OSError:
        return None

    req = _read_json(run_dir / "req.json")
    prompt = ""
    session_id = None
    scheduled_job_id = None
    if isinstance(req, dict):
        prompt = str(req.get("prompt") or "")
        ctx = req.get("context")
        if isinstance(ctx, dict):
            session_id = ctx.get("session_id") or None
            scheduled_job_id = ctx.get("scheduled_job_id") or None
        session_id = session_id or req.get("session_id") or None

    # A scheduled job that archived itself writes the same run shape as a skill
    # run. Keep the file as the read source but remember where it came from, so
    # 「定时任务」 filters and counters keep working for new reports too.
    archived_scheduled = run_dir.name.startswith(_SCHEDULED_RUN_PREFIX)
    if archived_scheduled and not scheduled_job_id:
        scheduled_job_id = run_dir.name.split("_")[-1] or None

    state = _read_json(run_dir / "state.json")
    run_status = None
    if isinstance(state, dict):
        run_status = state.get("status") or None

    head = _read_head(file_path, stat.st_size)
    filename = file_path.name

    # Probe files ("HELLOSTAR50PROBE") and scratch notes land in run dirs too.
    # A tiny file without a heading is machinery, not a report — but keep short
    # markdown that does have an H1, since that is a deliberate write-up.
    if stat.st_size < _MIN_REPORT_BYTES and not _H1_RE.search(head):
        return None

    return {
        "id": f"{run_dir.name}/{filename}",
        "source": "run",
        # Producer, distinct from storage: an archived scheduled report is a
        # real file (``source="run"``) that must still count as 定时任务.
        "origin": "scheduled" if archived_scheduled else "run",
        "job_id": scheduled_job_id,
        "run_id": run_dir.name,
        "filename": filename,
        "title": _extract_title(head, Path(filename).stem),
        "preview": _extract_preview(head),
        "size": stat.st_size,
        "updated_at": _iso(stat.st_mtime),
        "session_id": session_id,
        "skill": _extract_skill(prompt),
        "status": run_status,
        "subdir": "" if file_path.parent == run_dir else file_path.parent.name,
    }


def _session_transcript(svc: Any, session_id: str) -> Tuple[str, str]:
    """Return ``(prompt, latest long assistant reply)`` for one session.

    A scheduled run replies with the finished report in chat and writes no file.
    Taking the *last* assistant message above the size floor skips progress
    chatter ("数据已齐备，现在输出报告") while still preferring the newest take.
    """
    try:
        messages = svc.get_messages(session_id, limit=200)
    except Exception:  # noqa: BLE001 - a broken session must not break the list
        return "", ""
    prompt = ""
    reply = ""
    for message in messages:
        role = getattr(message, "role", None)
        content = getattr(message, "content", "") or ""
        if role == "user" and not prompt:
            prompt = content
        elif role == "assistant" and len(content.encode("utf-8")) >= _MIN_REPORT_BYTES:
            reply = content
    return prompt, reply


def _build_scheduled_meta(session: Any, prompt: str, reply: str) -> Dict[str, Any]:
    """Describe one scheduled-run reply in the same shape as a file report."""
    session_id = str(getattr(session, "session_id", "") or "")
    title = str(getattr(session, "title", "") or "")
    job_id = title[len(_SCHEDULED_TITLE_PREFIX) :].strip() or session_id
    updated_at = str(getattr(session, "updated_at", "") or getattr(session, "created_at", "") or "")
    head = reply[:_HEAD_BYTES]
    first_line = (prompt.strip().splitlines() or [""])[0][:48]
    fallback = first_line or f"定时研究 {job_id[:8]}"
    day = re.sub(r"[^0-9]", "", updated_at[:10]) or "report"
    return {
        "id": f"scheduled:{session_id}",
        "source": "scheduled",
        "origin": "scheduled",
        "run_id": "",
        "filename": f"scheduled-{job_id[:8]}-{day}.md",
        "title": _extract_title(head, fallback),
        "preview": _extract_preview(head),
        "size": len(reply.encode("utf-8")),
        "updated_at": updated_at,
        "session_id": session_id,
        "skill": _extract_skill(prompt),
        # A scheduled run finished, which is not newsworthy; only file-backed
        # runs carry a status badge (failures).
        "status": None,
        "subdir": "",
        "job_id": job_id,
    }


def _iso(timestamp: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def register_research_reports_routes(
    app: FastAPI,
    require_auth: Any | None = None,
) -> None:
    """Mount research-report routes onto ``app``.

    Resolves ``require_auth`` and ``RUNS_DIR`` from the host ``api_server``
    module, mirroring ``runs_routes`` so tests can monkeypatch the host.
    """
    import sys as _sys

    host = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")
    if host is None:
        raise RuntimeError(
            "register_research_reports_routes: api_server module not in sys.modules; "
            "ensure api_server is imported before calling this function"
        )

    if require_auth is None:
        require_auth = host.require_auth

    def _host_runs_dir() -> Path:
        h = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")
        return Path(h.RUNS_DIR)

    def _host_session_service():
        """Session runtime, when the host enables one (None in bare tests)."""
        h = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")
        getter = getattr(h, "_get_session_service", None) if h is not None else None
        if getter is None:
            return None
        try:
            return getter()
        except Exception:  # noqa: BLE001 - archive must survive a cold runtime
            return None

    def _safe_filename(name: str) -> str:
        # Filenames are routinely Chinese (``巴菲特Checklist-小商品城.md``), so the
        # shared ASCII-only path validator cannot be used here. Guard traversal
        # by comparing the resolved parent instead.
        if not name or "/" in name or "\\" in name or name in {".", ".."}:
            raise HTTPException(status_code=400, detail="invalid filename")
        if Path(name).suffix.lower() not in _REPORT_SUFFIXES:
            raise HTTPException(status_code=400, detail="unsupported report type")
        return name

    def _safe_run_id(run_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", run_id or "") or ".." in run_id:
            raise HTTPException(status_code=400, detail="invalid run_id")
        return run_id

    def _collect(limit: int) -> List[Dict[str, Any]]:
        runs_dir = _host_runs_dir()
        reports: List[Dict[str, Any]] = []
        for run_dir in _iter_run_dirs(runs_dir):
            for subdir in _REPORT_SUBDIRS:
                base = run_dir / subdir if subdir else run_dir
                if not base.is_dir():
                    continue
                try:
                    entries = list(base.iterdir())
                except OSError:
                    continue
                for entry in entries:
                    if not entry.is_file():
                        continue
                    if entry.suffix.lower() not in _REPORT_SUFFIXES:
                        continue
                    if entry.stem.lower() in _SKIP_STEMS:
                        continue
                    meta = _build_report_meta(run_dir, entry)
                    if meta:
                        reports.append(meta)
            if len(reports) >= limit:
                break

        # Scheduled runs never write files, so their finished replies live only
        # in the session transcript. Merge them in, skipping any session whose
        # report already exists on disk (newer runs archive both).
        svc = _host_session_service()
        if svc is not None:
            covered = {r.get("session_id") for r in reports if r.get("session_id")}
            try:
                sessions = svc.list_sessions(limit=min(_MAX_SCHEDULED_SESSIONS, max(limit, 60)))
            except Exception:  # noqa: BLE001 - listing sessions is best-effort
                sessions = []
            for session in sessions:
                title = str(getattr(session, "title", "") or "")
                if not title.startswith(_SCHEDULED_TITLE_PREFIX):
                    continue
                session_id = str(getattr(session, "session_id", "") or "")
                if not session_id or session_id in covered:
                    continue
                prompt, reply = _session_transcript(svc, session_id)
                if not reply:
                    continue
                reports.append(_build_scheduled_meta(session, prompt, reply))

        reports.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return reports[:limit]

    @app.get("/research-reports", dependencies=[Depends(require_auth)])
    async def list_research_reports(
        limit: int = Query(60, ge=1, le=500, description="Max reports to return"),
        skill: Optional[str] = Query(None, description="Filter by skill id"),
    ):
        """List archived research reports, newest first."""
        reports = _collect(limit if not skill else 500)
        if skill:
            reports = [r for r in reports if r.get("skill") == skill]
        return {
            "reports": reports,
            "total": len(reports),
            "runs_dir": str(_host_runs_dir()),
        }

    @app.get(
        "/research-reports/sessions/{session_id}",
        dependencies=[Depends(require_auth)],
    )
    async def get_scheduled_research_report(session_id: str):
        """Return the finished reply of one scheduled research session.

        Declared before ``/{run_id}/{filename}`` so the literal ``sessions``
        segment wins over the run-id placeholder.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session_id or ""):
            raise HTTPException(status_code=400, detail="invalid session_id")
        svc = _host_session_service()
        if svc is None:
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="session runtime not enabled",
            )
        try:
            session = svc.get_session(session_id)
        except Exception:  # noqa: BLE001
            session = None
        title = str(getattr(session, "title", "") or "") if session is not None else ""
        if session is None or not title.startswith(_SCHEDULED_TITLE_PREFIX):
            raise HTTPException(status_code=404, detail=f"report {session_id} not found")

        prompt, reply = _session_transcript(svc, session_id)
        if not reply:
            raise HTTPException(status_code=404, detail=f"session {session_id} has no report")
        return {**_build_scheduled_meta(session, prompt, reply), "content": reply}

    @app.get("/research-reports/{run_id}/{filename}", dependencies=[Depends(require_auth)])
    async def get_research_report(run_id: str, filename: str):
        """Return one report's full markdown content."""
        run_id = _safe_run_id(run_id)
        filename = _safe_filename(filename)
        runs_dir = _host_runs_dir()
        run_dir = runs_dir / run_id
        if not run_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"run {run_id} not found")

        allowed_dirs = {(run_dir.resolve()), (run_dir / "artifacts").resolve()}
        candidates = [run_dir / filename, run_dir / "artifacts" / filename]
        for path in candidates:
            if not path.is_file():
                continue
            # Reject symlinks / traversal that escape the run directory.
            if path.resolve().parent not in allowed_dirs:
                raise HTTPException(status_code=400, detail="invalid filename")
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"failed to read report: {exc}",
                ) from exc
            meta = _build_report_meta(run_dir, path) or {}
            return {**meta, "content": content}

        raise HTTPException(status_code=404, detail=f"report {filename} not found in run {run_id}")

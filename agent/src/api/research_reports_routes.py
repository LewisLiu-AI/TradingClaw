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
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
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
    match = _H1_RE.search(head)
    if match:
        title = re.sub(r"[*_`]", "", match.group(1)).strip()
        if title:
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
    return match.group(1) if match else None


def _build_report_meta(run_dir: Path, file_path: Path) -> Optional[Dict[str, Any]]:
    try:
        stat = file_path.stat()
    except OSError:
        return None

    req = _read_json(run_dir / "req.json")
    prompt = ""
    session_id = None
    if isinstance(req, dict):
        prompt = str(req.get("prompt") or "")
        ctx = req.get("context")
        if isinstance(ctx, dict):
            session_id = ctx.get("session_id") or None
        session_id = session_id or req.get("session_id") or None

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

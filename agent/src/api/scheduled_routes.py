"""Scheduled research HTTP routes.

Mounted by ``agent/api_server.py`` via ``register_scheduled_routes(app, ...)``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys as _sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.config.accessor import get_env_config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SCHEDULED_RESEARCH_SCHEDULER_ENV = "VIBE_TRADING_ENABLE_SCHEDULER"
_SCHEDULED_RESEARCH_TRUE_VALUES = {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# Module-level state
# ---------------------------------------------------------------------------

_scheduled_research_store: Any = None
_scheduled_research_executor: Any = None
# Strong references to in-flight manual run-now tasks so they are not
# garbage-collected before finishing (asyncio only keeps weak refs).
_manual_run_tasks: set = set()


def _scheduled_research_scheduler_enabled() -> bool:
    """Return whether scheduled research execution is enabled."""
    return get_env_config().agent_tuning.vibe_trading_enable_scheduler


def _get_scheduled_research_store():
    """Return the singleton ScheduledResearchJobStore, creating it on first call."""
    global _scheduled_research_store
    if _scheduled_research_store is None:
        from src.scheduled_research.store import ScheduledResearchJobStore

        _scheduled_research_store = ScheduledResearchJobStore()
    return _scheduled_research_store


def _archive_scheduled_report(host, job, session_id: str, content: str) -> Optional[str]:
    """Persist a scheduled reply as a markdown report under ``RUNS_DIR``.

    A scheduled run only ever answers in chat, so without this the daily report
    exists solely inside the session transcript. Writing a run-shaped directory
    (``req.json`` + ``state.json`` + the report) makes it show up in the research
    report archive with a real file to read and download.

    Best effort: archiving must never turn a completed run into a failure.
    """
    text = (content or "").strip()
    if len(text.encode("utf-8")) < 200:
        return None
    runs_dir = getattr(host, "RUNS_DIR", None)
    if not runs_dir:
        return None

    now = datetime.now()
    job_id = str(getattr(job, "id", "") or uuid.uuid4().hex)
    run_id = f"scheduled_{now.strftime('%Y%m%d_%H%M%S')}_{job_id[:8]}"
    run_dir = Path(runs_dir) / run_id
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "req.json").write_text(
            json.dumps(
                {
                    "prompt": str(getattr(job, "prompt", "") or ""),
                    "context": {"session_id": session_id, "scheduled_job_id": job_id},
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        (run_dir / "state.json").write_text(
            json.dumps({"status": "success"}, ensure_ascii=False),
            encoding="utf-8",
        )
        (run_dir / f"scheduled-{now.strftime('%Y%m%d-%H%M')}.md").write_text(
            text + "\n", encoding="utf-8"
        )
    except OSError:
        logger.warning("scheduled report archive failed for job %s", job_id, exc_info=True)
        return None
    logger.info("scheduled report archived to %s", run_dir)
    return run_id


async def _dispatch_scheduled_research_job(job) -> None:
    """Run one scheduled research job through the session runtime.

    Waits for the agent run to reach a terminal state, then — when the job's
    ``config["channels"]`` lists delivery targets — publishes the final reply
    to every channel-bound chat on those channels (e.g. the Feishu/WeChat users
    that paired with the bot). The executor's ``COMPLETED`` state therefore
    means "run finished", not merely "enqueued".
    """
    host = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")
    svc = host._get_session_service()
    if not svc:
        raise RuntimeError("Session runtime not enabled")
    # Pass a copy so the session runtime's internal config writes (e.g.
    # include_shell_tools) do not mutate the persisted scheduled-run config.
    session = svc.create_session(
        title=f"scheduled-research:{job.id}", config=dict(job.config)
    )
    logger.info(
        "dispatching scheduled research job %s via session %s",
        job.id,
        session.session_id,
    )
    send_result = await svc.send_message(session.session_id, job.prompt)
    attempt_id = send_result.get("attempt_id") if isinstance(send_result, dict) else None

    reply = await _wait_for_scheduled_reply(svc, session.session_id, attempt_id)
    if reply is None:
        raise TimeoutError("scheduled research run produced no reply within the timeout")
    reply = await _ensure_full_report_reply(svc, session.session_id, reply)

    # Archive before delivery: the report archive is the durable copy, channel
    # delivery is best-effort.
    _archive_scheduled_report(host, job, session.session_id, reply.content)
    await _deliver_scheduled_result(host, reply.content, job)


async def _run_scheduled_research_job_now(job) -> None:
    """Execute one manual run-now trigger for *job* without moving its schedule.

    Mirrors the executor's lifecycle bookkeeping (``RUNNING`` →
    ``COMPLETED``/``FAILED``, ``last_run_at``) but never advances
    ``next_run_at``: a manual trigger is an extra run and must not shift the
    job's cadence.
    """
    from src.scheduled_research.models import JobStatus

    try:
        await _dispatch_scheduled_research_job(job)
        final_status = JobStatus.COMPLETED
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.error(
            "manual scheduled research run failed for job %s", job.id, exc_info=True
        )
        final_status = JobStatus.FAILED

    job.last_run_at = int(time.time() * 1000)
    job.status = final_status
    # Same completion guard as the executor: a concurrent DELETE or POST for
    # the same id must not be overwritten by this run's bookkeeping.
    current = _get_scheduled_research_store().get(job.id)
    if current is not None and current.created_at == job.created_at:
        _get_scheduled_research_store().upsert(job)
    else:
        logger.info(
            "scheduled research job %s deleted or replaced during manual run; "
            "skipping completion write",
            job.id,
        )


def _scheduled_run_timeout_s() -> float:
    """Return how long a scheduled research run may take before it times out."""
    raw = os.environ.get("VIBE_TRADING_SCHEDULED_RUN_TIMEOUT_S", "").strip()
    if raw.isdigit():
        return float(raw)
    return 3600.0


# ---------------------------------------------------------------------------
# Archive-stub guard
#
# Known failure mode (2026-11-11~13, the 科创50 job): the model writes the full
# report into its reasoning stream and answers with a short bookkeeping ack
# like「已存档（仅结论索引，正文即上方全文）」. Reasoning is visible in Feishu
# chats (``show_reasoning`` defaults to true) but is never archived to the
# report library nor delivered to WeChat/App — only the final reply text is.
# Detect such stub replies and re-ask inside the same session so the report
# itself lands in the reply.
# ---------------------------------------------------------------------------

_STUB_REASK_MAX = 2
# A reply shorter than this without a markdown title cannot carry a real report.
_STUB_MIN_BODY_CHARS = 1200

_STUB_REASK_PROMPT = (
    "你上一条回复只是一个「已存档/存档索引」式的确认，没有包含报告正文——这是不合格的最终回复。\n\n"
    "事实澄清：你的思考过程（thinking）不会被归档为研报，也不会投递到微信、App 研报库；"
    "只有你的最终回复正文才会被归档和投递。把正文写在思考里等于正文永久丢失。\n\n"
    "请立刻把完整报告作为你的下一条回复重新输出：以 markdown 一级标题（#）开头，"
    "包含报告中承诺的全部章节、表格与数据，一字不少，不要再附带任何存档说明或索引。"
)


def _looks_like_archive_stub(content: str | None) -> bool:
    """Heuristic for "bookkeeping ack instead of the report itself" replies.

    Real reports lead with a markdown title and are long; archive stubs are
    short and lead with 存档-style phrasing (or claim the body is "above").
    """
    text = (content or "").strip()
    if not text:
        return True
    if text.lstrip().startswith("#"):
        return False
    return len(text) < _STUB_MIN_BODY_CHARS


async def _ensure_full_report_reply(session_service, session_id: str, reply):
    """Re-ask inside the session until the reply carries the report itself.

    Bounded by ``_STUB_REASK_MAX``; the last reply (stub or not) is returned so
    archive/delivery degrade to best-effort instead of failing the run.
    """
    for _ in range(_STUB_REASK_MAX):
        if not _looks_like_archive_stub(getattr(reply, "content", "")):
            return reply
        logger.warning(
            "scheduled reply in session %s looks like an archive stub; re-asking",
            session_id,
        )
        send_result = await session_service.send_message(session_id, _STUB_REASK_PROMPT)
        attempt_id = (
            send_result.get("attempt_id") if isinstance(send_result, dict) else None
        )
        next_reply = await _wait_for_scheduled_reply(
            session_service, session_id, attempt_id
        )
        if next_reply is None:
            break
        reply = next_reply
    return reply


async def _wait_for_scheduled_reply(session_service, session_id: str, attempt_id: str | None):
    """Poll for the assistant reply linked to ``attempt_id``.

    Mirrors ``ChannelRuntime._wait_for_reply``: returns the first assistant
    message whose ``linked_attempt_id`` matches, falling back to the most recent
    assistant message when the run never links one. Returns ``None`` on timeout.
    """
    deadline = time.monotonic() + _scheduled_run_timeout_s()
    last_assistant = None
    while time.monotonic() < deadline:
        messages = session_service.get_messages(session_id, limit=200)
        for message in reversed(messages):
            if getattr(message, "role", None) != "assistant":
                continue
            if attempt_id and getattr(message, "linked_attempt_id", None) != attempt_id:
                if last_assistant is None:
                    last_assistant = message
                continue
            return message
        await asyncio.sleep(2)
    return last_assistant


def _available_delivery_channels() -> List[Dict[str, Any]]:
    """Return configured-and-enabled channels usable as delivery targets.

    Reads the structured agent config (``agent.json``/``agent.yaml``) and keeps
    only channels whose section has ``enabled: true``.
    """
    from src.channels.config import load_channels_config
    from src.channels.registry import inspect_channels

    statuses = inspect_channels(load_channels_config())
    return [
        {"name": name, "display_name": info.get("display_name") or name}
        for name, info in sorted(statuses.items())
        if info.get("enabled")
    ]


async def _deliver_scheduled_result(host, content: str, job) -> None:
    """Publish a scheduled result to bound chats on the job's target channels.

    Targets come from ``job.config["channels"]`` (channel names, e.g.
    ``["feishu", "weixin"]``). For each target, every chat bound to that channel
    in the channel runtime's session map receives the result. Best effort: a
    missing channel runtime or an empty session map simply skips delivery.

    The full result is delivered untruncated — channels own message-size
    handling (e.g. the Feishu channel splits oversized cards).
    """
    config = job.config if isinstance(job.config, dict) else {}
    channels = config.get("channels") or []
    if not isinstance(channels, list) or not channels:
        return
    runtime = host._get_channel_runtime() if hasattr(host, "_get_channel_runtime") else None
    if runtime is None or getattr(runtime, "bus", None) is None:
        logger.info("scheduled result delivery skipped: channel runtime not available")
        return

    from src.channels.bus.events import OutboundMessage

    text = content.strip()
    if not text:
        return
    prompt_preview = job.prompt.strip().replace("\n", " ")[:40]
    payload = f"📊 定时研究结果 · {prompt_preview}\n\n{text}"

    session_map = getattr(runtime, "_session_map", None) or {}
    for channel_name in channels:
        targets = [key for key in session_map if key.partition(":")[0] == channel_name]
        if not targets:
            targets = _fallback_scheduled_targets(runtime, channel_name)
        for key in targets:
            _, sep, chat_id = key.partition(":")
            if not sep:
                continue
            await runtime.bus.publish_outbound(
                OutboundMessage(
                    channel=channel_name,
                    chat_id=chat_id,
                    content=payload,
                    metadata={"_scheduled_result": True, "job_id": job.id},
                )
            )
            logger.info("scheduled result queued for %s:%s", channel_name, chat_id)


def _fallback_scheduled_targets(runtime, channel_name: str) -> list[str]:
    """Return fixed targets for a channel that has no inbound-bound chat.

    Push-only channels (the MyFinance app) never receive an inbound message, so
    they never appear in the runtime session map. Such a channel declares its
    own ``scheduled_targets()``; anything else keeps the historical behaviour
    of "no session, no delivery".
    """
    manager = getattr(runtime, "manager", None)
    channel = getattr(manager, "channels", {}).get(channel_name) if manager else None
    if channel is None:
        return []
    try:
        chat_ids = channel.scheduled_targets()
    except Exception:  # noqa: BLE001 - one bad channel must not break the rest
        logger.warning(
            "scheduled result: %s.scheduled_targets() failed", channel_name, exc_info=True
        )
        return []
    return [f"{channel_name}:{chat_id}" for chat_id in chat_ids if chat_id]


def _get_scheduled_research_executor():
    """Return the singleton scheduled research executor."""
    global _scheduled_research_executor
    if _scheduled_research_executor is None:
        from src.scheduled_research.executor import ScheduledResearchExecutor

        _scheduled_research_executor = ScheduledResearchExecutor(
            _get_scheduled_research_store(),
            _dispatch_scheduled_research_job,
            enabled=_scheduled_research_scheduler_enabled(),
        )
    return _scheduled_research_executor


def _start_scheduled_research_executor() -> None:
    """Start scheduled research execution when explicitly enabled."""
    if not _scheduled_research_scheduler_enabled():
        return
    _get_scheduled_research_executor().start()


async def _stop_scheduled_research_executor() -> None:
    """Stop scheduled research execution if it was started."""
    executor = _scheduled_research_executor
    if executor is not None:
        await executor.stop()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class CreateScheduledRunRequest(BaseModel):
    """Request body for POST /scheduled-runs."""

    id: Optional[str] = Field(
        None, description="Job id; auto-generated UUID when omitted"
    )
    prompt: str = Field(
        ..., min_length=1, description="Research prompt or backtest description"
    )
    schedule: str = Field(
        ..., min_length=1, description="Interval-ms or 5-field cron expression"
    )
    next_run_at: Optional[int] = Field(
        None, description="Epoch-ms for next run; defaults to now"
    )
    config: Dict[str, Any] = Field(
        default_factory=dict, description="Optional backtest parameters"
    )
    timezone: Optional[str] = Field(
        None, description="IANA timezone key the cron schedule is evaluated in"
    )


class ScheduledRunResponse(BaseModel):
    """API response for a single scheduled job."""

    id: str
    prompt: str
    schedule: str
    next_run_at: int
    status: str
    created_at: int
    config: Dict[str, Any] = Field(default_factory=dict)
    timezone: Optional[str] = None


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

AuthDep = Callable[..., Awaitable[Any] | Any]


def register_scheduled_routes(
    app: FastAPI,
    require_auth: AuthDep | None = None,
) -> None:
    """Mount the scheduled routes onto ``app``.

    Resolves ``require_auth`` from the host ``api_server`` module via
    ``sys.modules`` when not passed explicitly.
    """
    host = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")

    if host is None:
        raise RuntimeError(
            "register_scheduled_routes: api_server module not in sys.modules; "
            "ensure api_server is imported before calling this function"
        )

    if require_auth is None:
        require_auth = host.require_auth

    def _host_validate_path_param(value: str, kind: str) -> None:
        h = _sys.modules.get("api_server") or _sys.modules.get("agent.api_server")
        h._validate_path_param(value, kind)

    # --- Routes ---

    @app.post(
        "/scheduled-runs",
        response_model=ScheduledRunResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_auth)],
    )
    async def create_scheduled_run(
        request: CreateScheduledRunRequest,
    ) -> ScheduledRunResponse:
        """Create (or replace) a scheduled research job.

        The job is persisted immediately. No execution is triggered.
        """
        from src.scheduled_research.models import (
            JobStatus,
            ScheduledResearchJob,
            validate_schedule,
            validate_timezone,
        )

        try:
            validate_schedule(request.schedule)
            validate_timezone(request.timezone)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        now_ms = int(time.time() * 1000)
        job_id = request.id or str(uuid.uuid4())
        # Replacing an existing job (the UI "edit" path) must not reset its
        # next-run to now: that would fire the task immediately. Preserve the
        # existing schedule position unless the caller overrides it explicitly.
        existing = _get_scheduled_research_store().get(job_id) if request.id else None
        next_run_at = (
            request.next_run_at
            if request.next_run_at is not None
            else (existing.next_run_at if existing is not None else now_ms)
        )
        job = ScheduledResearchJob(
            id=job_id,
            prompt=request.prompt,
            schedule=request.schedule,
            next_run_at=next_run_at,
            status=JobStatus.PENDING,
            created_at=now_ms,
            config=request.config,
            timezone=request.timezone,
        )
        _get_scheduled_research_store().upsert(job)
        return ScheduledRunResponse(**job.to_dict())

    @app.get(
        "/scheduled-runs",
        response_model=List[ScheduledRunResponse],
        dependencies=[Depends(require_auth)],
    )
    async def list_scheduled_runs(
        status_filter: Optional[str] = Query(None, alias="status"),
        limit: int = Query(50, ge=1, le=200),
    ) -> List[ScheduledRunResponse]:
        """List scheduled research jobs, optionally filtered by status."""
        jobs = _get_scheduled_research_store().list_jobs(
            status=status_filter, limit=limit
        )
        return [ScheduledRunResponse(**j.to_dict()) for j in jobs]

    @app.get(
        "/scheduled-runs/available-channels",
        response_model=List[Dict[str, Any]],
        dependencies=[Depends(require_auth)],
    )
    async def list_available_channels() -> List[Dict[str, Any]]:
        """List configured-and-enabled channels a job can deliver results to."""
        return _available_delivery_channels()

    @app.post(
        "/scheduled-runs/{job_id}/run",
        response_model=ScheduledRunResponse,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(require_auth)],
    )
    async def run_scheduled_run_now(job_id: str) -> ScheduledRunResponse:
        """Trigger one immediate manual run of a scheduled research job.

        Returns 202 once the run is accepted; execution continues in the
        background and the job's ``status``/``last_run_at`` update when it
        finishes. The persisted schedule position is left untouched.
        """
        from src.scheduled_research.models import JobStatus

        _host_validate_path_param(job_id, "job_id")
        job = _get_scheduled_research_store().get(job_id)
        if job is None:
            raise HTTPException(
                status_code=404, detail=f"scheduled run {job_id} not found"
            )
        if job.status == JobStatus.RUNNING:
            raise HTTPException(
                status_code=409,
                detail=f"scheduled run {job_id} is already running",
            )
        # Flip to RUNNING synchronously so the executor poller skips this job
        # while the manual run is in flight.
        job.status = JobStatus.RUNNING
        _get_scheduled_research_store().upsert(job)
        task = asyncio.create_task(_run_scheduled_research_job_now(job))
        _manual_run_tasks.add(task)
        task.add_done_callback(_manual_run_tasks.discard)
        return ScheduledRunResponse(**job.to_dict())

    @app.delete(
        "/scheduled-runs/{job_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_auth)],
    )
    async def delete_scheduled_run(job_id: str) -> None:
        """Cancel (delete) a scheduled research job by id."""
        _host_validate_path_param(job_id, "job_id")
        removed = _get_scheduled_research_store().delete(job_id)
        if not removed:
            raise HTTPException(
                status_code=404, detail=f"scheduled run {job_id} not found"
            )

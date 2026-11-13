"""Unit tests for the scheduled-reply archive-stub guard.

The guard exists because a scheduled run can answer with a short「已存档」ack
while the actual report sits in the (never-archived) reasoning stream. These
tests pin the stub heuristic and the bounded re-ask loop.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from src.api.scheduled_routes import (
    _STUB_REASK_MAX,
    _ensure_full_report_reply,
    _looks_like_archive_stub,
)


def _msg(content: str, attempt_id: str | None = "a1") -> SimpleNamespace:
    return SimpleNamespace(
        role="assistant", linked_attempt_id=attempt_id, content=content
    )


class FakeSessionService:
    """Scripted session service: each send_message reveals the next reply."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.sent: list[str] = []

    async def send_message(self, session_id: str, message: str) -> dict:
        self.sent.append(message)
        return {"attempt_id": f"a{len(self.sent) + 1}"}

    def get_messages(self, session_id: str, limit: int = 200):
        if not self.sent:
            return [_msg("user prompt", "a1")]
        # The reply to the last sent message is the most recent assistant message.
        reply = self.replies[min(len(self.sent) - 1, len(self.replies) - 1)]
        return [_msg("user prompt", "a1"), _msg(reply, f"a{len(self.sent) + 1}")]


# --- stub heuristic ---------------------------------------------------------


def test_report_with_title_is_not_stub() -> None:
    body = "# 科创50 预警打分 ｜ 2026-11-13 盘后定格\n\n" + "正文" * 200
    assert not _looks_like_archive_stub(body)


def test_archive_ack_is_stub() -> None:
    assert _looks_like_archive_stub("已存档（仅结论索引，正文即上方全文）。")
    assert _looks_like_archive_stub("**已存档（仅索引）**\n- memory…")
    assert _looks_like_archive_stub("**报告已输出完毕（全文 7 段式），定格数据已归档。**")


def test_empty_is_stub() -> None:
    assert _looks_like_archive_stub("")
    assert _looks_like_archive_stub("  ")


def test_long_body_without_title_is_not_stub() -> None:
    # No title, but substantial content — deliver it rather than loop.
    assert not _looks_like_archive_stub("长正文" * 700)


# --- bounded re-ask loop ----------------------------------------------------


def _run(coro) -> None:
    asyncio.run(coro)


async def _scenario_reask_prompts_once_and_takes_full_reply() -> None:
    svc = FakeSessionService(["# 完整报告\n\n" + "正文" * 300])
    stub = SimpleNamespace(role="assistant", content="已存档（仅结论索引）。")
    reply = await _ensure_full_report_reply(svc, "sess-1", stub)
    assert reply.content.startswith("# 完整报告")
    assert len(svc.sent) == 1
    assert "已存档" in svc.sent[0] and "思考" in svc.sent[0]


def test_reask_prompts_once_and_takes_full_reply() -> None:
    _run(_scenario_reask_prompts_once_and_takes_full_reply())


async def _scenario_reask_is_bounded_and_returns_last_reply() -> None:
    svc = FakeSessionService(["已存档。", "已存档。", "已存档。"])
    stub = SimpleNamespace(role="assistant", content="已存档。")
    reply = await _ensure_full_report_reply(svc, "sess-1", stub)
    assert len(svc.sent) == _STUB_REASK_MAX
    assert reply.content == "已存档。"


def test_reask_is_bounded_and_returns_last_reply() -> None:
    _run(_scenario_reask_is_bounded_and_returns_last_reply())


async def _scenario_no_reask_when_reply_is_already_full() -> None:
    svc = FakeSessionService([])
    full = SimpleNamespace(role="assistant", content="# 报告\n\n" + "正文" * 300)
    reply = await _ensure_full_report_reply(svc, "sess-1", full)
    assert reply is full
    assert svc.sent == []


def test_no_reask_when_reply_is_already_full() -> None:
    _run(_scenario_no_reask_when_reply_is_already_full())

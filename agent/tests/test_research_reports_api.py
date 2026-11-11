"""API tests for the research-report archive (``/research-reports``).

The Berkshire page lists the markdown files the agent writes into
``RUNS_DIR/<run_id>/``. Two things must hold:

* metadata is recovered from the run directory itself — the H1 becomes the
  title, ``req.json`` supplies the skill id and originating session id, and
  machine files such as ``run_card.md`` never show up as "reports";
* the content endpoint stays inside that run directory (no traversal out of
  ``RUNS_DIR``), since filenames are user-visible and Chinese-encoded.

Loopback ``TestClient`` (127.0.0.1) bypasses dev-mode auth, matching
``test_alpha_bench_api.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api_server

REPORT_BODY = """# 巴菲特买入前 Checklist — 小商品城（600415.SH）

> 按 investment-checklist 技能执行

在义乌建市场、把商位租给 210 万种小商品的商户收租金与选位费。

| 关卡 | 评分 |
|---|---|
| ① 能力圈 | ★★★★☆ |
"""


def _client() -> TestClient:
    return TestClient(api_server.app, client=("127.0.0.1", 50000))


@pytest.fixture()
def runs_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A miniature RUNS_DIR with one real report, one decoy and one nested report."""
    root = tmp_path / "runs"

    run_a = root / "20261107_111328_14_d423a1"
    run_a.mkdir(parents=True)
    (run_a / "巴菲特Checklist-小商品城.md").write_text(REPORT_BODY, encoding="utf-8")
    (run_a / "run_card.md").write_text("# internal\n", encoding="utf-8")
    (run_a / "req.json").write_text(
        json.dumps(
            {
                "prompt": '请先调用 load_skill("investment-checklist") 加载技能，快速筛「小商品城」',
                "context": {"session_id": "febe942f4899"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_a / "state.json").write_text('{"status": "success"}', encoding="utf-8")

    run_b = root / "20261106_120000_01_abcdef"
    (run_b / "artifacts").mkdir(parents=True)
    (run_b / "artifacts" / "行业漏斗-半导体.md").write_text(
        "# 半导体行业漏斗\n\n从设备到材料逐个环节过筛。\n", encoding="utf-8"
    )

    # A run with no report at all must not break the scan.
    (root / "20261105_000000_00_empty").mkdir()

    # Probe files / scratch notes are not reports.
    (root / "20260922_220022_38_73f56f").mkdir()
    (root / "20260922_220022_38_73f56f" / "t.txt").write_text("HELLOSTAR50PROBE\n", encoding="utf-8")

    monkeypatch.setattr(api_server, "RUNS_DIR", root, raising=False)
    return root


def test_lists_reports_with_metadata(runs_dir: Path) -> None:
    response = _client().get("/research-reports")
    assert response.status_code == 200

    payload = response.json()
    reports = payload["reports"]
    assert len(reports) == 2, reports

    by_filename = {item["filename"]: item for item in reports}
    checklist = by_filename["巴菲特Checklist-小商品城.md"]
    assert checklist["title"].startswith("巴菲特买入前 Checklist")
    assert checklist["skill"] == "investment-checklist"
    assert checklist["session_id"] == "febe942f4899"
    assert checklist["status"] == "success"
    assert checklist["preview"].startswith("在义乌建市场")
    assert checklist["size"] == len(REPORT_BODY.encode("utf-8"))

    nested = by_filename["行业漏斗-半导体.md"]
    assert nested["subdir"] == "artifacts"

    # Machine files and probes are not research reports.
    assert "run_card.md" not in by_filename
    assert "t.txt" not in by_filename


def test_reports_sorted_newest_first(runs_dir: Path) -> None:
    reports = _client().get("/research-reports").json()["reports"]
    assert [item["updated_at"] for item in reports] == sorted(
        [item["updated_at"] for item in reports], reverse=True
    )


def test_limit_and_skill_filter(runs_dir: Path) -> None:
    client = _client()
    assert len(client.get("/research-reports?limit=1").json()["reports"]) == 1

    filtered = client.get("/research-reports?skill=investment-checklist").json()["reports"]
    assert [item["filename"] for item in filtered] == ["巴菲特Checklist-小商品城.md"]


def test_detail_returns_markdown(runs_dir: Path) -> None:
    response = _client().get(
        "/research-reports/20261107_111328_14_d423a1/巴菲特Checklist-小商品城.md"
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["content"] == REPORT_BODY
    assert payload["skill"] == "investment-checklist"


def test_detail_reaches_artifacts_subdir(runs_dir: Path) -> None:
    response = _client().get("/research-reports/20261106_120000_01_abcdef/行业漏斗-半导体.md")
    assert response.status_code == 200
    assert "半导体行业漏斗" in response.json()["content"]


def test_missing_report_is_404(runs_dir: Path) -> None:
    client = _client()
    assert client.get("/research-reports/20261107_111328_14_d423a1/nope.md").status_code == 404
    assert client.get("/research-reports/does_not_exist/x.md").status_code == 404


def test_rejects_traversal_and_unsupported_types(runs_dir: Path) -> None:
    client = _client()
    assert client.get("/research-reports/..%2F..%2Fetc/passwd.md").status_code in (400, 404)
    assert client.get("/research-reports/20261107_111328_14_d423a1/..%2Freq.json").status_code in (
        400,
        404,
    )
    # Only markdown-ish files are browsable.
    assert client.get("/research-reports/20261107_111328_14_d423a1/req.json").status_code == 400


def test_missing_runs_dir_degrades_to_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_server, "RUNS_DIR", tmp_path / "nope", raising=False)
    response = _client().get("/research-reports")
    assert response.status_code == 200
    assert response.json()["reports"] == []


# ---------------------------------------------------------------------------
# Scheduled-run reports: the reply lives only in the session transcript
# ---------------------------------------------------------------------------

SCHEDULED_REPLY = """## A股盘前扫描 · 2026年11月6日（周五）

数据基准：11/05 收盘，隔夜美东 11/05 收盘。

### 一、昨日A股复盘

指数先冲高后回落，AI 硬件出货与低位接力同时发生。
"""

SCHEDULED_PROMPT = "盘前扫描：按昨日异常成交量排名并总结隔夜新闻"


class _Msg:
    def __init__(self, role: str, content: str) -> None:
        self.role = role
        self.content = content


class _Session:
    def __init__(self, session_id: str, title: str, updated_at: str) -> None:
        self.session_id = session_id
        self.title = title
        self.updated_at = updated_at
        self.created_at = updated_at


class _FakeSessionService:
    def __init__(self, sessions, transcripts) -> None:
        self._sessions = sessions
        self._transcripts = transcripts

    def list_sessions(self, limit: int = 50):
        return self._sessions[:limit]

    def get_session(self, session_id: str):
        return next((s for s in self._sessions if s.session_id == session_id), None)

    def get_messages(self, session_id: str, limit: int = 200):
        return self._transcripts.get(session_id, [])


@pytest.fixture()
def scheduled_service(runs_dir: Path, monkeypatch: pytest.MonkeyPatch) -> _FakeSessionService:
    sessions = [
        _Session(
            "918d8afbd535",
            "scheduled-research:aaf9b07c-3f91-4c98-9ea3-12378254b378",
            "2026-11-06T00:31:00+00:00",
        ),
        _Session(
            "9e93021c841c",
            "scheduled-research:f1df20dd-b65d-4041-aff7-caeea8275268",
            "2026-11-06T14:01:00+00:00",
        ),
        # A chat the user started by hand must never be mistaken for a report.
        _Session("manual001", "巴菲特 · 买入前 Checklist · 海天味业", "2026-11-06T15:00:00+00:00"),
    ]
    transcripts = {
        "918d8afbd535": [_Msg("user", SCHEDULED_PROMPT), _Msg("assistant", SCHEDULED_REPLY)],
        "9e93021c841c": [
            _Msg("user", "使用技能 star50-warning 给科创50打分，如果触发模型更新规则则更新模型"),
            _Msg("assistant", "数据已齐备，现在输出报告。"),
            _Msg(
                "assistant",
                "## 科创50 (000688.SH) 预警打分\n\n"
                "**91/100 高危（重回）｜模型维持 v2.4｜三规则均未触发**\n\n"
                "### 一句话结论\n\n"
                "政策底反弹被打断但未被证伪：今日低开 -5.05% 后完全回补缺口，"
                "长上影回落收 -2.60%，主线链条全灭，量能萎缩 23.6%。\n",
            ),
        ],
        "manual001": [_Msg("user", "海天味业"), _Msg("assistant", "# 不该出现\n\n手工会话。")],
    }
    service = _FakeSessionService(sessions, transcripts)
    monkeypatch.setattr(api_server, "_get_session_service", lambda: service)
    return service


def test_scheduled_sessions_appear_as_reports(
    runs_dir: Path, scheduled_service: _FakeSessionService
) -> None:
    reports = _client().get("/research-reports").json()["reports"]
    scheduled = [r for r in reports if r["source"] == "scheduled"]

    assert len(scheduled) == 2, scheduled
    by_session = {r["session_id"]: r for r in scheduled}

    briefing = by_session["918d8afbd535"]
    assert briefing["title"] == "A股盘前扫描 · 2026年11月6日（周五）"
    assert briefing["job_id"].startswith("aaf9b07c")
    assert briefing["preview"].startswith("数据基准")
    assert briefing["skill"] is None
    assert briefing["filename"].endswith(".md")

    star50 = by_session["9e93021c841c"]
    # Progress chatter is skipped in favour of the actual report.
    assert star50["title"] == "科创50 (000688.SH) 预警打分"
    assert star50["skill"] == "star50-warning"

    # Hand-started chats stay out of the archive.
    assert "manual001" not in by_session


def test_scheduled_reports_sorted_with_file_reports(
    runs_dir: Path, scheduled_service: _FakeSessionService
) -> None:
    reports = _client().get("/research-reports").json()["reports"]
    assert [r["updated_at"] for r in reports] == sorted(
        [r["updated_at"] for r in reports], reverse=True
    )
    assert {r["source"] for r in reports} == {"run", "scheduled"}


def test_scheduled_detail_returns_chat_reply(
    runs_dir: Path, scheduled_service: _FakeSessionService
) -> None:
    response = _client().get("/research-reports/sessions/918d8afbd535")
    assert response.status_code == 200
    payload = response.json()
    assert payload["content"] == SCHEDULED_REPLY
    assert payload["source"] == "scheduled"

    # Only scheduled sessions are readable here.
    assert _client().get("/research-reports/sessions/manual001").status_code == 404
    assert _client().get("/research-reports/sessions/does-not-exist").status_code == 404


def test_scheduled_session_without_report_is_skipped(runs_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session(
        "empty0001",
        "scheduled-research:00000000-0000-0000-0000-000000000000",
        "2026-11-06T00:00:00+00:00",
    )
    service = _FakeSessionService([session], {"empty0001": [_Msg("user", "hi")]})
    monkeypatch.setattr(api_server, "_get_session_service", lambda: service)

    reports = _client().get("/research-reports").json()["reports"]
    assert [r for r in reports if r["source"] == "scheduled"] == []
    assert _client().get("/research-reports/sessions/empty0001").status_code == 404


def test_ordinal_heading_falls_back_to_the_prompt(
    runs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reply that opens straight into the outline has no document title."""
    session = _Session(
        "ordinal001",
        "scheduled-research:11111111-2222-3333-4444-555555555555",
        "2026-11-04T22:00:00+00:00",
    )
    body = (
        "## 一、昨日A股复盘\n\n"
        "指数低开高走，成交额较前一日放大 12%，北向资金净流入 38 亿。"
        "板块层面 AI 硬件领涨、低位补涨跟随，两市涨停 62 家、跌停 9 家，"
        "情绪指标回到中枢上方，但量能仍未有效突破，需要观察三个交易日。\n\n"
        "## 八、一句话总结\n\n"
        "维持中性偏多，等主线明朗再加仓。\n"
    )
    service = _FakeSessionService(
        [session],
        {"ordinal001": [_Msg("user", "盘前扫描：按昨日异常成交量排名并总结隔夜新闻"), _Msg("assistant", body)]},
    )
    monkeypatch.setattr(api_server, "_get_session_service", lambda: service)

    scheduled = [r for r in _client().get("/research-reports").json()["reports"] if r["source"] == "scheduled"]
    assert len(scheduled) == 1
    assert scheduled[0]["title"] == "盘前扫描：按昨日异常成交量排名并总结隔夜新闻"


def test_browser_navigation_serves_the_spa_shell(runs_dir: Path) -> None:
    """``/research-reports`` is both an API route and a page: html wins for tabs."""
    index = Path(api_server.__file__).resolve().parent.parent / "frontend" / "dist" / "index.html"
    if not index.exists():
        pytest.skip("frontend/dist not built in this checkout")

    response = _client().get("/research-reports", headers={"accept": "text/html"})
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]

    # XHR still reaches the JSON endpoint.
    api_response = _client().get("/research-reports", headers={"accept": "*/*"})
    assert api_response.headers["content-type"].startswith("application/json")


# ---------------------------------------------------------------------------
# Newer scheduled runs archive their reply as a run directory
# ---------------------------------------------------------------------------

ARCHIVED_JOB_ID = "aaf9b07c-3f91-4c98-9ea3-12378254b378"
ARCHIVED_RUN_ID = "scheduled_20261109_083000_aaf9b07c"
ARCHIVED_BODY = SCHEDULED_REPLY + (
    "\n### 二、昨日异常成交量排名\n\n"
    "中际旭创、工业富联、寒武纪成交额居前，换手率均超过 8%，"
    "资金集中在算力硬件与半导体设备两条线上。\n"
)


def _write_archived_run(root: Path, session_id: str = "archived01") -> Path:
    """Reproduce what ``_archive_scheduled_report`` writes to disk."""
    run_dir = root / ARCHIVED_RUN_ID
    run_dir.mkdir(parents=True)
    (run_dir / "scheduled-20261109-0830.md").write_text(ARCHIVED_BODY, encoding="utf-8")
    (run_dir / "req.json").write_text(
        json.dumps(
            {
                "prompt": SCHEDULED_PROMPT,
                "context": {"session_id": session_id, "scheduled_job_id": ARCHIVED_JOB_ID},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "state.json").write_text('{"status": "success"}', encoding="utf-8")
    return run_dir


def test_archived_scheduled_run_keeps_scheduled_origin(runs_dir: Path) -> None:
    """A file-backed scheduled report stays readable *and* counts as 定时任务."""
    _write_archived_run(runs_dir)

    reports = _client().get("/research-reports").json()["reports"]
    archived = next(r for r in reports if r["run_id"] == ARCHIVED_RUN_ID)

    # Storage is a file, so the reader must use the run endpoint...
    assert archived["source"] == "run"
    assert archived["filename"] == "scheduled-20261109-0830.md"
    # ...while the producer is the scheduled job.
    assert archived["origin"] == "scheduled"
    assert archived["job_id"] == ARCHIVED_JOB_ID
    assert archived["session_id"] == "archived01"
    assert archived["title"] == "A股盘前扫描 · 2026年11月6日（周五）"

    detail = _client().get(f"/research-reports/{ARCHIVED_RUN_ID}/scheduled-20261109-0830.md")
    assert detail.status_code == 200
    assert detail.json()["content"] == ARCHIVED_BODY
    assert detail.json()["origin"] == "scheduled"


def test_plain_run_reports_keep_run_origin(runs_dir: Path) -> None:
    reports = _client().get("/research-reports").json()["reports"]
    checklist = next(r for r in reports if r["filename"] == "巴菲特Checklist-小商品城.md")
    assert checklist["origin"] == "run"
    assert checklist["job_id"] is None


def test_archive_writes_a_listable_report(runs_dir: Path) -> None:
    """End-to-end: the dispatcher's archive call shows up in the archive list."""
    from types import SimpleNamespace

    from src.api.scheduled_routes import _archive_scheduled_report

    job = SimpleNamespace(id=ARCHIVED_JOB_ID, prompt=SCHEDULED_PROMPT)
    host = SimpleNamespace(RUNS_DIR=str(runs_dir))

    run_id = _archive_scheduled_report(host, job, "archived01", ARCHIVED_BODY)
    assert run_id
    assert run_id.startswith("scheduled_")

    reports = _client().get("/research-reports").json()["reports"]
    archived = next(r for r in reports if r["run_id"] == run_id)
    assert archived["origin"] == "scheduled"
    assert archived["job_id"] == ARCHIVED_JOB_ID
    assert archived["session_id"] == "archived01"
    assert archived["status"] == "success"


def test_archived_report_is_not_duplicated_by_the_session_fallback(
    runs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the run is on disk the chat-reply fallback must skip that session."""
    _write_archived_run(runs_dir, session_id="archived01")
    session = _Session("archived01", f"scheduled-research:{ARCHIVED_JOB_ID}", "2026-11-09T00:30:00+00:00")
    service = _FakeSessionService(
        [session],
        {"archived01": [_Msg("user", SCHEDULED_PROMPT), _Msg("assistant", ARCHIVED_BODY)]},
    )
    monkeypatch.setattr(api_server, "_get_session_service", lambda: service)

    reports = [
        r for r in _client().get("/research-reports").json()["reports"] if r["session_id"] == "archived01"
    ]
    assert len(reports) == 1, reports
    assert reports[0]["source"] == "run"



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

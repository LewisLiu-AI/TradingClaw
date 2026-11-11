import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ResearchReportSummary } from "@/lib/api";
import { ResearchReports } from "../ResearchReports";

vi.mock("react-markdown", () => ({
  default: ({ children }: { children: string }) => <div data-testid="markdown">{children}</div>,
}));
vi.mock("remark-gfm", () => ({ default: () => {} }));
vi.mock("rehype-highlight", () => ({ default: () => {} }));

const reload = vi.hoisted(() => vi.fn());
const reports: ResearchReportSummary[] = [
  {
    id: "20261107_111328_14_d423a1/巴菲特Checklist-小商品城.md",
    source: "run",
    run_id: "20261107_111328_14_d423a1",
    filename: "巴菲特Checklist-小商品城.md",
    title: "巴菲特买入前 Checklist — 小商品城",
    preview: "在义乌建市场收租金。",
    size: 6997,
    updated_at: new Date().toISOString(),
    session_id: "febe942f4899",
    skill: "investment-checklist",
    status: "success",
    subdir: "",
  },
  {
    id: "scheduled:918d8afbd535",
    source: "scheduled",
    run_id: "",
    filename: "scheduled-aaf9b07c-20261106.md",
    title: "A股盘前扫描 · 2026年11月6日（周五）",
    preview: "指数先冲高后回落。",
    size: 12915,
    updated_at: new Date().toISOString(),
    session_id: "918d8afbd535",
    skill: null,
    status: "completed",
    subdir: "",
    job_id: "aaf9b07c-3f91-4c98-9ea3-12378254b378",
  },
  {
    // Newer scheduled runs archive themselves as a run dir: `source` is the
    // storage (a readable file) while `origin` is still the scheduled job.
    id: "scheduled_20261109_083000_aaf9b07c/scheduled-20261109-0830.md",
    source: "run",
    origin: "scheduled",
    run_id: "scheduled_20261109_083000_aaf9b07c",
    filename: "scheduled-20261109-0830.md",
    title: "A股盘前扫描 · 2026年11月9日（周一）",
    preview: "隔夜美股收涨。",
    size: 14002,
    updated_at: new Date().toISOString(),
    session_id: "archived01",
    skill: null,
    status: "success",
    subdir: "",
    job_id: "aaf9b07c-3f91-4c98-9ea3-12378254b378",
  },
];

vi.mock("@/hooks/useResearchReports", () => ({
  useResearchReports: () => ({ reports, loading: false, error: null, reload }),
}));

describe("ResearchReports page", () => {
  it("summarises both report sources", () => {
    render(
      <MemoryRouter>
        <ResearchReports />
      </MemoryRouter>,
    );

    expect(screen.getByRole("heading", { name: "研报库" })).toBeInTheDocument();
    expect(screen.getByText("全部研报")).toBeInTheDocument();
    expect(screen.getByText("技能产出")).toBeInTheDocument();
    expect(screen.getAllByText("定时任务").length).toBeGreaterThan(0);

    // One skill report + one scheduled run.
    expect(screen.getByText("A股盘前扫描 · 2026年11月6日（周五）")).toBeInTheDocument();
    expect(screen.getByText("巴菲特买入前 Checklist — 小商品城")).toBeInTheDocument();
  });

  it("counts archived scheduled runs as 定时任务, not as skill output", () => {
    render(
      <MemoryRouter>
        <ResearchReports />
      </MemoryRouter>,
    );

    // 2 scheduled (one chat-only, one archived to disk) + 1 skill report.
    expect(screen.getByText("自动归档").parentElement).toHaveTextContent("2");
    expect(screen.getByText("1 个技能")).toBeInTheDocument();
  });

  it("refreshes the archive on demand", async () => {
    render(
      <MemoryRouter>
        <ResearchReports />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(reload).toHaveBeenCalled();
  });
});

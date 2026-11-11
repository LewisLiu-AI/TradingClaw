import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReportLibrary } from "../ReportLibrary";
import type { ResearchReportSummary } from "@/lib/api";

vi.mock("react-markdown", () => ({
  default: ({ children }: { children: string }) => <div data-testid="markdown">{children}</div>,
}));
vi.mock("remark-gfm", () => ({ default: () => {} }));
vi.mock("rehype-highlight", () => ({ default: () => {} }));

const getResearchReport = vi.fn();
const getScheduledResearchReport = vi.fn();
vi.mock("@/lib/api", () => ({
  api: {
    getResearchReport: (...args: unknown[]) => getResearchReport(...args),
    getScheduledResearchReport: (...args: unknown[]) => getScheduledResearchReport(...args),
  },
}));

function makeReport(overrides: Partial<ResearchReportSummary> = {}): ResearchReportSummary {
  return {
    id: "20261107_111328_14_d423a1/巴菲特Checklist-小商品城.md",
    source: "run",
    run_id: "20261107_111328_14_d423a1",
    filename: "巴菲特Checklist-小商品城.md",
    title: "巴菲特买入前 Checklist — 小商品城（600415.SH）",
    preview: "在义乌建市场、把商位租给商户收租金与选位费。",
    size: 6997,
    updated_at: new Date().toISOString(),
    session_id: "febe942f4899",
    skill: "investment-checklist",
    status: "success",
    subdir: "",
    ...overrides,
  };
}

const TITLE = "巴菲特买入前 Checklist — 小商品城（600415.SH）";

const baseProps = {
  loading: false,
  error: null,
  onReload: vi.fn(),
  onOpenSession: vi.fn(),
};

describe("ReportLibrary", () => {
  beforeEach(() => {
    getResearchReport.mockReset();
    getScheduledResearchReport.mockReset();
  });

  it("lists archived reports with skill name, time and filename", () => {
    render(<ReportLibrary reports={[makeReport()]} {...baseProps} />);

    expect(screen.getByText(TITLE)).toBeInTheDocument();
    // skill id is translated back to the catalogue label
    expect(screen.getAllByText("买入前 Checklist").length).toBeGreaterThan(0);
    expect(screen.getByText("巴菲特Checklist-小商品城.md")).toBeInTheDocument();
  });

  it("shows an empty state instead of a bare list", () => {
    render(<ReportLibrary reports={[]} {...baseProps} />);
    expect(screen.getByText("还没有存档的研报")).toBeInTheDocument();
  });

  it("surfaces load errors with a retry", async () => {
    const onReload = vi.fn();
    render(
      <ReportLibrary reports={[]} {...baseProps} error="boom" onReload={onReload} />,
    );
    expect(screen.getByText("研报列表没加载出来")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(onReload).toHaveBeenCalled();
  });

  it("filters rows by the search box", async () => {
    const reports = [
      makeReport(),
      makeReport({
        id: "run2/行业漏斗.md",
        run_id: "run2",
        filename: "行业漏斗.md",
        title: "半导体行业漏斗",
        skill: null,
      }),
    ];
    render(<ReportLibrary reports={reports} {...baseProps} />);
    expect(screen.getByText("半导体行业漏斗")).toBeInTheDocument();

    await userEvent.type(screen.getByPlaceholderText("搜研报标题 / 文件名"), "小商品");
    expect(screen.getByText(TITLE)).toBeInTheDocument();
    expect(screen.queryByText("半导体行业漏斗")).not.toBeInTheDocument();
  });

  it("opens the viewer and renders markdown content", async () => {
    getResearchReport.mockResolvedValue({
      ...makeReport(),
      content: "# 正文\n\n六关评分表。",
    });
    render(<ReportLibrary reports={[makeReport()]} {...baseProps} />);

    await userEvent.click(screen.getByRole("button", { name: `打开研报 ${TITLE}` }));

    await waitFor(() =>
      expect(getResearchReport).toHaveBeenCalledWith(
        "20261107_111328_14_d423a1",
        "巴菲特Checklist-小商品城.md",
      ),
    );
    expect(await screen.findByTestId("markdown")).toHaveTextContent("六关评分表");
    expect(screen.getByRole("button", { name: /下载 .md/ })).toBeEnabled();
  });

  it("links back to the originating session", async () => {
    getResearchReport.mockResolvedValue({ ...makeReport(), content: "正文" });
    const onOpenSession = vi.fn();
    render(
      <ReportLibrary reports={[makeReport()]} {...baseProps} onOpenSession={onOpenSession} />,
    );

    await userEvent.click(screen.getByRole("button", { name: `打开研报 ${TITLE}` }));
    await userEvent.click(await screen.findByText("回到原会话"));
    expect(onOpenSession).toHaveBeenCalledWith("febe942f4899");
  });

  it("reports a viewer failure without crashing the list", async () => {
    getResearchReport.mockRejectedValue(new Error("404 not found"));
    render(<ReportLibrary reports={[makeReport()]} {...baseProps} />);

    await userEvent.click(screen.getByRole("button", { name: `打开研报 ${TITLE}` }));
    expect(await screen.findByText("打不开这份研报")).toBeInTheDocument();
    expect(screen.getByText("404 not found")).toBeInTheDocument();
  });

  it("reads scheduled runs back from the session transcript", async () => {
    const scheduled = makeReport({
      id: "scheduled:918d8afbd535",
      source: "scheduled",
      run_id: "",
      filename: "scheduled-aaf9b07c-20261106.md",
      title: "A股盘前扫描 · 2026年11月6日（周五）",
      skill: null,
      session_id: "918d8afbd535",
    });
    getScheduledResearchReport.mockResolvedValue({ ...scheduled, content: "## 一、昨日A股复盘" });
    render(<ReportLibrary reports={[scheduled]} {...baseProps} />);

    // The row is labelled as a scheduled job, not as a skill report.
    expect(screen.getByText("定时任务")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: `打开研报 ${scheduled.title}` }),
    );
    expect(getScheduledResearchReport).toHaveBeenCalledWith("918d8afbd535");
    expect(getResearchReport).not.toHaveBeenCalled();
    expect(await screen.findByTestId("markdown")).toHaveTextContent("昨日A股复盘");
  });

  it("filters scheduled reports into their own bucket", async () => {
    const scheduled = makeReport({
      id: "scheduled:918d8afbd535",
      source: "scheduled",
      run_id: "",
      filename: "scheduled-aaf9b07c-20261106.md",
      title: "A股盘前扫描 · 2026年11月6日（周五）",
      skill: null,
      session_id: "918d8afbd535",
    });
    render(<ReportLibrary reports={[makeReport(), scheduled]} {...baseProps} />);

    await userEvent.click(screen.getByRole("button", { name: /定时任务 1/ }));
    expect(screen.getByText(scheduled.title)).toBeInTheDocument();
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });

  it("counts an archived scheduled run as 定时任务 but reads it from disk", async () => {
    // Newer scheduled runs write a run dir: storage is a file, producer is a job.
    const archived = makeReport({
      id: "scheduled_20261109_083000_aaf9b07c/scheduled-20261109-0830.md",
      source: "run",
      origin: "scheduled",
      job_id: "aaf9b07c-3f91-4c98-9ea3-12378254b378",
      run_id: "scheduled_20261109_083000_aaf9b07c",
      filename: "scheduled-20261109-0830.md",
      title: "A股盘前扫描 · 2026年11月9日（周一）",
      skill: null,
      session_id: "archived01",
    });
    getResearchReport.mockResolvedValue({ ...archived, content: "## 一、昨日A股复盘" });
    render(<ReportLibrary reports={[makeReport(), archived]} {...baseProps} />);

    // Bucketed under 定时任务 (alongside the skill report, which gets its own facet).
    await userEvent.click(screen.getByRole("button", { name: /定时任务 1/ }));
    expect(screen.getByText(archived.title)).toBeInTheDocument();
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: `打开研报 ${archived.title}` }));
    expect(getResearchReport).toHaveBeenCalledWith(
      "scheduled_20261109_083000_aaf9b07c",
      "scheduled-20261109-0830.md",
    );
    expect(getScheduledResearchReport).not.toHaveBeenCalled();
    expect(await screen.findByTestId("markdown")).toHaveTextContent("昨日A股复盘");
  });
});

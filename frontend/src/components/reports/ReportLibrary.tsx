import { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import {
  ArrowLeft,
  ArrowUpRight,
  Check,
  ClipboardCopy,
  Download,
  FileText,
  Loader2,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { api, type ResearchReportDetail, type ResearchReportSummary } from "@/lib/api";
import { getSkill } from "@/lib/berkshireSkills";
import { cn } from "@/lib/utils";

const remarkPlugins = [remarkGfm];
const rehypePlugins = [rehypeHighlight];

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function dayLabel(iso: string): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "更早";
  const then = new Date(ts);
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86_400_000;
  const diff = startOfToday - new Date(then.getFullYear(), then.getMonth(), then.getDate()).getTime();
  if (diff <= 0) return "今天";
  if (diff <= dayMs) return "昨天";
  if (diff <= dayMs * 7) return "本周";
  if (diff <= dayMs * 30) return "本月";
  return `${then.getFullYear()} 年 ${then.getMonth() + 1} 月`;
}

function clockLabel(iso: string): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  return new Date(ts).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
}

function skillLabel(skill: string | null): string {
  if (!skill) return "通用研究";
  return getSkill(skill)?.name ?? skill;
}

/** Reports a scheduled job produced, whether stored as a file or a chat reply. */
export function isScheduledReport(report: {
  source: string;
  origin?: "run" | "scheduled" | null;
}): boolean {
  return (report.origin ?? report.source) === "scheduled";
}

/** Facet a report belongs to: scheduled runs are their own bucket. */
function facetKey(report: {
  source: string;
  origin?: "run" | "scheduled" | null;
  skill: string | null;
}): string {
  if (isScheduledReport(report)) return "__scheduled__";
  return report.skill ?? "__generic__";
}

function facetLabel(key: string): string {
  if (key === "__scheduled__") return "定时任务";
  if (key === "__generic__") return "通用研究";
  return skillLabel(key);
}

interface Props {
  reports: ResearchReportSummary[];
  loading: boolean;
  error: string | null;
  onReload: () => void;
  onOpenSession: (sessionId: string) => void;
}

export function ReportLibrary({ reports, loading, error, onReload, onOpenSession }: Props) {
  const [query, setQuery] = useState("");
  const [skill, setSkill] = useState<string>("all");
  const [selected, setSelected] = useState<ResearchReportSummary | null>(null);

  // Only offer skill filters that actually have reports behind them.
  const skillOptions = useMemo(() => {
    const counts = new Map<string, number>();
    for (const report of reports) {
      counts.set(facetKey(report), (counts.get(facetKey(report)) ?? 0) + 1);
    }
    return Array.from(counts.entries())
      .map(([id, count]) => ({ id, count, label: facetLabel(id) }))
      .sort((a, b) => b.count - a.count);
  }, [reports]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return reports.filter((report) => {
      if (skill !== "all" && facetKey(report) !== skill) return false;
      if (!needle) return true;
      const haystack = [report.title, report.filename, report.skill, report.preview]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [reports, query, skill]);

  const grouped = useMemo(() => {
    const buckets: { label: string; items: ResearchReportSummary[] }[] = [];
    for (const report of filtered) {
      const label = dayLabel(report.updated_at);
      const last = buckets[buckets.length - 1];
      if (last && last.label === label) last.items.push(report);
      else buckets.push({ label, items: [report] });
    }
    return buckets;
  }, [filtered]);

  return (
    <div className="min-w-0">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative w-full sm:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜研报标题 / 文件名"
            className="w-full rounded-lg border bg-card py-2 pl-9 pr-8 text-sm outline-none transition placeholder:text-muted-foreground/60 focus:border-primary/60 focus:ring-2 focus:ring-primary/15"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
              aria-label="清空搜索"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <div className="flex flex-1 items-center gap-2 overflow-x-auto pb-1 sm:pb-0">
          <button
            type="button"
            onClick={() => setSkill("all")}
            className={cn(
              "shrink-0 rounded-full border px-2.5 py-1 text-[11px] transition",
              skill === "all"
                ? "border-primary/40 bg-primary/10 font-medium text-primary"
                : "bg-card text-muted-foreground hover:border-border hover:text-foreground",
            )}
          >
            全部 {reports.length}
          </button>
          {skillOptions.slice(0, 6).map((option) => (
            <button
              key={option.id}
              type="button"
              onClick={() => setSkill(option.id)}
              className={cn(
                "shrink-0 rounded-full border px-2.5 py-1 text-[11px] transition",
                skill === option.id
                  ? "border-primary/40 bg-primary/10 font-medium text-primary"
                  : "bg-card text-muted-foreground hover:border-border hover:text-foreground",
              )}
            >
              {option.label} {option.count}
            </button>
          ))}
          <button
            type="button"
            onClick={onReload}
            className="ml-auto shrink-0 rounded-lg border bg-card p-1.5 text-muted-foreground transition hover:text-foreground"
            aria-label="刷新研报列表"
            title="刷新"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
          </button>
        </div>
      </div>

      {loading && reports.length === 0 ? (
        <div className="mt-4 space-y-2">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-16 animate-pulse rounded-xl bg-muted/50" />
          ))}
        </div>
      ) : error ? (
        <div className="mt-4 rounded-xl border border-warning/30 bg-warning/5 p-4">
          <p className="text-xs font-semibold text-warning">研报列表没加载出来</p>
          <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">{error}</p>
          <button
            type="button"
            onClick={onReload}
            className="mt-2 text-[11px] font-medium text-primary hover:underline"
          >
            重试
          </button>
        </div>
      ) : filtered.length === 0 ? (
        <div className="mt-4 rounded-xl border border-dashed bg-card/50 px-6 py-14 text-center">
          <FileText className="mx-auto h-6 w-6 text-muted-foreground/40" />
          <p className="mt-2 text-sm font-medium">
            {reports.length === 0 ? "还没有存档的研报" : "没有匹配的研报"}
          </p>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            {reports.length === 0
              ? "跑一个技能，Agent 写出的 Markdown 报告会自动出现在这里，点开就能读。"
              : "换个关键词，或者切回「全部」。"}
          </p>
        </div>
      ) : (
        <div className="mt-4 space-y-5">
          {grouped.map((group) => (
            <section key={group.label}>
              <div className="mb-2 flex items-baseline gap-2">
                <h2 className="text-xs font-semibold text-muted-foreground">{group.label}</h2>
                <span className="text-[11px] text-muted-foreground/60">{group.items.length}</span>
              </div>
              <div className="space-y-1.5">
                {group.items.map((report) => (
                  <button
                    key={report.id}
                    type="button"
                    onClick={() => setSelected(report)}
                    aria-label={`打开研报 ${report.title}`}
                    className="group flex w-full items-start gap-3 rounded-xl border bg-card px-3.5 py-3 text-left transition hover:border-primary/40 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
                  >
                    <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                      <FileText className="h-4 w-4" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="truncate text-[13px] font-semibold">{report.title}</span>
                        {report.status && report.status !== "success" && (
                          <span className="shrink-0 rounded bg-muted px-1 py-0.5 text-[9px] text-muted-foreground">
                            {report.status}
                          </span>
                        )}
                      </span>
                      {report.preview && (
                        <span className="mt-0.5 line-clamp-1 block text-[11px] leading-relaxed text-muted-foreground">
                          {report.preview}
                        </span>
                      )}
                      <span className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted-foreground/70">
                        {isScheduledReport(report) ? (
                          <span className="rounded bg-muted px-1.5 py-0.5 font-medium text-muted-foreground">
                            定时任务
                          </span>
                        ) : (
                          <span className="rounded bg-primary/10 px-1.5 py-0.5 font-medium text-primary">
                            {skillLabel(report.skill)}
                          </span>
                        )}
                        <span>{clockLabel(report.updated_at)}</span>
                        <span className="text-muted-foreground/30">·</span>
                        <span>{formatBytes(report.size)}</span>
                        <span className="truncate font-mono text-muted-foreground/50">
                          {report.filename}
                        </span>
                      </span>
                    </span>
                    <ArrowUpRight className="mt-1 h-4 w-4 shrink-0 text-muted-foreground/30 transition group-hover:text-primary" />
                  </button>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}

      {selected && (
        <ReportViewer
          report={selected}
          onClose={() => setSelected(null)}
          onOpenSession={onOpenSession}
        />
      )}
    </div>
  );
}

function ReportViewer({
  report,
  onClose,
  onOpenSession,
}: {
  report: ResearchReportSummary;
  onClose: () => void;
  onOpenSession: (sessionId: string) => void;
}) {
  const [detail, setDetail] = useState<ResearchReportDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setDetail(null);
    const request =
      report.source === "scheduled" && report.session_id
        ? api.getScheduledResearchReport(report.session_id)
        : api.getResearchReport(report.run_id, report.filename);
    request
      .then((payload) => {
        if (!cancelled) setDetail(payload);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "研报打开失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [report.source, report.session_id, report.run_id, report.filename]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const content = detail?.content ?? "";

  const copyAll = () => {
    if (!content) return;
    void navigator.clipboard.writeText(content).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    });
  };

  const download = () => {
    if (!content) return;
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = report.filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/45 p-3 backdrop-blur-[2px] sm:p-6">
      <button
        type="button"
        aria-label="关闭"
        onClick={onClose}
        className="absolute inset-0 h-full w-full cursor-default"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="report-viewer-title"
        className="relative z-10 flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border bg-card shadow-xl"
      >
        <header className="flex items-start gap-3 border-b px-5 py-4">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <FileText className="h-4 w-4" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="report-viewer-title" className="truncate text-sm font-semibold">
              {content ? (detail?.title ?? report.title) : report.title}
            </h2>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted-foreground/70">
              <span
                className={cn(
                  "rounded px-1.5 py-0.5 font-medium",
                  report.source === "scheduled"
                    ? "bg-muted text-muted-foreground"
                    : "bg-primary/10 text-primary",
                )}
              >
                {isScheduledReport(report)
                  ? "定时任务"
                  : skillLabel(report.skill ?? detail?.skill ?? null)}
              </span>
              <span>{new Date(report.updated_at).toLocaleString("zh-CN")}</span>
              <span className="text-muted-foreground/30">·</span>
              <span>{formatBytes(report.size)}</span>
              {content && (
                <>
                  <span className="text-muted-foreground/30">·</span>
                  <span>{content.length.toLocaleString("zh-CN")} 字</span>
                </>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-muted-foreground transition hover:bg-muted hover:text-foreground"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-7">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-16 text-xs text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在读取研报…
            </div>
          ) : error ? (
            <div className="rounded-xl border border-warning/30 bg-warning/5 p-4">
              <p className="text-xs font-semibold text-warning">打不开这份研报</p>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">{error}</p>
            </div>
          ) : (
            <article
              className="prose prose-sm dark:prose-invert max-w-none leading-relaxed [&>h1:first-child]:hidden prose-table:border prose-table:border-border/50 prose-th:bg-muted/30 prose-th:px-3 prose-th:py-1.5 prose-td:px-3 prose-td:py-1.5 prose-th:text-left prose-th:text-xs prose-th:font-medium prose-td:text-xs prose-h1:text-xl prose-h2:text-base prose-h2:mt-6 prose-blockquote:border-l-primary/40 prose-blockquote:text-muted-foreground"
            >
              <ReactMarkdown remarkPlugins={remarkPlugins} rehypePlugins={rehypePlugins}>
                {content}
              </ReactMarkdown>
            </article>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t px-5 py-3">
          <p className="truncate font-mono text-[10px] text-muted-foreground/60">
            {report.source === "scheduled"
              ? `session ${report.session_id ?? ""}`
              : `runs/${report.run_id}/${report.filename}`}
          </p>
          <div className="flex shrink-0 items-center gap-2">
            {report.session_id && (
              <button
                type="button"
                onClick={() => onOpenSession(report.session_id as string)}
                className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] text-muted-foreground transition hover:bg-muted hover:text-foreground"
              >
                <ArrowLeft className="h-3 w-3" />
                回到原会话
              </button>
            )}
            <button
              type="button"
              onClick={copyAll}
              disabled={!content}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] text-muted-foreground transition hover:bg-muted hover:text-foreground disabled:opacity-50"
            >
              {copied ? <Check className="h-3 w-3 text-success" /> : <ClipboardCopy className="h-3 w-3" />}
              {copied ? "已复制" : "复制"}
            </button>
            <button
              type="button"
              onClick={download}
              disabled={!content}
              className="inline-flex items-center gap-1 rounded-lg bg-primary px-2.5 py-1.5 text-[11px] font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
            >
              <Download className="h-3 w-3" />
              下载 .md
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}

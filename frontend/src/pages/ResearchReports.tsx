import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { CalendarClock, FileText, RefreshCw, Sparkles } from "lucide-react";
import { ReportLibrary, isScheduledReport } from "@/components/reports/ReportLibrary";
import { useResearchReports } from "@/hooks/useResearchReports";
import { cn } from "@/lib/utils";

/**
 * Standalone research report archive.
 *
 * Two producers feed it: skills that write markdown into a run directory, and
 * scheduled jobs that only answer in chat (their reply is read back from the
 * session transcript). Both are surfaced together so "where did yesterday's
 * 盘前扫描 go" never needs a filesystem lookup.
 */
export function ResearchReports() {
  const navigate = useNavigate();
  const { reports, loading, error, reload } = useResearchReports(120);

  const stats = useMemo(() => {
    const scheduled = reports.filter((r) => isScheduledReport(r)).length;
    const skills = new Set(
      reports.filter((r) => !isScheduledReport(r) && r.skill).map((r) => r.skill as string),
    );
    return { total: reports.length, scheduled, skills: skills.size };
  }, [reports]);

  return (
    <div className="mx-auto max-w-5xl">
      <header className="rounded-2xl border bg-card px-5 py-5">
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <FileText className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <h1 className="text-base font-semibold">研报库</h1>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              技能与定时任务写出的报告都汇总在这里。点开直接读，可复制全文、下载 .md，或回到原会话追问。
            </p>
          </div>
          <button
            type="button"
            onClick={() => void reload()}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border bg-card px-2.5 py-1.5 text-[11px] text-muted-foreground transition hover:text-foreground"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            刷新
          </button>
        </div>

        <div className="mt-4 grid grid-cols-3 gap-2 sm:gap-3">
          <Stat label="全部研报" value={stats.total} />
          <Stat label="技能产出" value={stats.total - stats.scheduled} hint={`${stats.skills} 个技能`} />
          <Stat label="定时任务" value={stats.scheduled} hint="自动归档" icon />
        </div>
      </header>

      <div className="mt-5">
        <ReportLibrary
          reports={reports}
          loading={loading}
          error={error}
          onReload={() => void reload()}
          onOpenSession={(sessionId) => navigate(`/agent?session=${sessionId}`)}
        />
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-dashed bg-card/50 px-4 py-3 text-[11px] text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <Sparkles className="h-3.5 w-3.5 text-primary/70" />
          技能跑完把 Markdown 写进 run 目录，落盘后自动收录
        </span>
        <span className="inline-flex items-center gap-1.5">
          <CalendarClock className="h-3.5 w-3.5 text-primary/70" />
          定时任务即使没写文件，也会从会话里把最终报告捞出来归档
        </span>
        <button
          type="button"
          onClick={() => navigate("/scheduled")}
          className="ml-auto font-medium text-primary hover:underline"
        >
          管理定时任务 →
        </button>
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  hint,
  icon = false,
}: {
  label: string;
  value: number;
  hint?: string;
  icon?: boolean;
}) {
  return (
    <div className="rounded-xl border bg-background/60 px-3 py-2.5">
      <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
        {icon && <CalendarClock className="h-3 w-3" />}
        {label}
      </div>
      <div className="mt-1 flex items-baseline gap-1.5">
        <span className="text-lg font-semibold leading-none">{value}</span>
        {hint && <span className="text-[10px] text-muted-foreground/70">{hint}</span>}
      </div>
    </div>
  );
}

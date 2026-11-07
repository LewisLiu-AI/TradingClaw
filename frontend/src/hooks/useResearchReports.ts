import { useCallback, useEffect, useState } from "react";
import { api, type ResearchReportSummary } from "@/lib/api";

/**
 * Report archive for the Berkshire page.
 *
 * Reports are plain files under `agent/runs/<run_id>/`, so the only thing that
 * can go wrong is the request itself — keep the error string around and let the
 * UI degrade to "none yet" rather than blocking the whole page.
 */
export function useResearchReports(limit = 80) {
  const [reports, setReports] = useState<ResearchReportSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (showSpinner = false) => {
      if (showSpinner) setLoading(true);
      setError(null);
      try {
        const payload = await api.listResearchReports(limit);
        setReports(Array.isArray(payload.reports) ? payload.reports : []);
      } catch (err) {
        setReports([]);
        setError(err instanceof Error ? err.message : "研报列表加载失败");
      } finally {
        setLoading(false);
      }
    },
    [limit],
  );

  useEffect(() => {
    void load(true);
  }, [load]);

  return { reports, loading, error, reload: load };
}

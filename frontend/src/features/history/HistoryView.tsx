import { useEffect, useState } from "react";
import { GitCompare, RefreshCw } from "lucide-react";
import { api } from "../../services/api";
import type { Project } from "../../types/project";
import type { User } from "../../types/system";

export interface ProjectHistoryItem {
  audit_id: string;
  audit_type: string;
  branch: string;
  commit_sha: string;
  status: string;
  verdict: string | null;
  executed_tests: number;
  passed_tests: number;
  failed_tests: number;
  findings_total: number;
  critical_findings: number;
  created_at: string | null;
  finished_at: string | null;
}

export interface AuditComparison {
  project_id: string;
  base_audit: { id: string; branch: string; commit_sha: string; verdict: string | null };
  target_audit: { id: string; branch: string; commit_sha: string; verdict: string | null };
  fixed_findings: Array<{ code: string; title: string; severity: string; module: string }>;
  new_findings: Array<{ code: string; title: string; severity: string; module: string }>;
  recurring_findings: Array<{ code: string; title: string; severity: string; module: string }>;
  improved_functionalities: Array<{ module: string; name: string; from: string; to: string }>;
  regressed_functionalities: Array<{ module: string; name: string; from: string; to: string }>;
  delta_summary: {
    fixed_count: number;
    new_count: number;
    recurring_count: number;
    findings_delta: number;
    improved_functionalities_count: number;
    regressed_functionalities_count: number;
  };
}

export function HistoryView({ user }: { user: User | null }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [history, setHistory] = useState<ProjectHistoryItem[]>([]);
  const [baseId, setBaseId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [comparison, setComparison] = useState<AuditComparison | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function loadProjects() {
    if (!user) return;
    setError(null);
    try {
      const items = await api.listProjects();
      setProjects(items);
      if (items.length > 0 && !projectId) {
        setProjectId(items[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando proyectos.");
    }
  }

  async function loadHistory(pid: string) {
    if (!pid) return;
    setError(null);
    setComparison(null);
    try {
      const items = await api.getProjectHistory(pid);
      setHistory(items);
      if (items.length >= 2) {
        setTargetId(items[0].audit_id);
        setBaseId(items[1].audit_id);
      } else {
        setBaseId("");
        setTargetId("");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando historial.");
    }
  }

  useEffect(() => {
    void loadProjects();
  }, [user]);

  useEffect(() => {
    if (projectId) void loadHistory(projectId);
  }, [projectId]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en <strong>Acceso y sesión</strong> para revisar el historial de auditorías.
      </div>
    );
  }

  async function handleCompare() {
    if (!baseId || !targetId || baseId === targetId) return;
    setError(null);
    try {
      setComparison(await api.compareAudits(baseId, targetId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error comparando auditorías.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <label className="text-xs font-medium text-slate-700">Proyecto:</label>
          <select
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          onClick={() => projectId && void loadHistory(projectId)}
          className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Recargar
        </button>
      </div>

      {error && (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      )}

      <div className="overflow-hidden rounded-md border border-slate-200 bg-white">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
            <tr>
              <th className="px-3 py-2">Rama / Commit</th>
              <th className="px-3 py-2">Estado</th>
              <th className="px-3 py-2">Dictamen</th>
              <th className="px-3 py-2">Pruebas (OK/Fail)</th>
              <th className="px-3 py-2">Hallazgos</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {history.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-3 py-6 text-center text-slate-500">
                  Sin auditorías registradas para este proyecto.
                </td>
              </tr>
            ) : (
              history.map((item) => (
                <tr key={item.audit_id}>
                  <td className="px-3 py-2.5 font-mono">
                    {item.branch} · {item.commit_sha ? item.commit_sha.slice(0, 7) : "—"}
                  </td>
                  <td className="px-3 py-2.5 font-mono">{item.status}</td>
                  <td className="px-3 py-2.5 font-mono uppercase">{item.verdict ?? "—"}</td>
                  <td className="px-3 py-2.5 font-mono">
                    {item.passed_tests}/{item.failed_tests}
                  </td>
                  <td className="px-3 py-2.5 font-mono">
                    {item.findings_total} ({item.critical_findings} crít.)
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {history.length >= 2 && (
        <div className="space-y-3 rounded-md border border-slate-200 bg-white p-4 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-slate-800">Comparar regresión:</span>
            <select
              value={baseId}
              onChange={(e) => setBaseId(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 font-mono text-xs"
            >
              {history.map((h) => (
                <option key={h.audit_id} value={h.audit_id}>
                  Base: {h.branch} ({h.audit_id.slice(0, 8)})
                </option>
              ))}
            </select>
            <select
              value={targetId}
              onChange={(e) => setTargetId(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 font-mono text-xs"
            >
              {history.map((h) => (
                <option key={h.audit_id} value={h.audit_id}>
                  Actual: {h.branch} ({h.audit_id.slice(0, 8)})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!baseId || !targetId || baseId === targetId}
              onClick={() => void handleCompare()}
              className="inline-flex items-center gap-1 rounded bg-slate-900 px-3 py-1.5 font-medium text-white disabled:opacity-50"
            >
              <GitCompare className="h-3.5 w-3.5" />
              Comparar
            </button>
          </div>

          {comparison && (
            <div className="grid gap-3 pt-2 md:grid-cols-3">
              <div className="rounded border border-emerald-200 bg-emerald-50 p-3">
                <div className="font-semibold text-emerald-900">
                  Corregidos ({comparison.delta_summary.fixed_count})
                </div>
                <ul className="mt-1 space-y-1 text-emerald-800">
                  {comparison.fixed_findings.map((f) => (
                    <li key={f.code}>
                      <span className="font-mono">{f.code}</span> — {f.title}
                    </li>
                  ))}
                </ul>
              </div>
              <div className="rounded border border-red-200 bg-red-50 p-3">
                <div className="font-semibold text-red-900">
                  Nuevos ({comparison.delta_summary.new_count})
                </div>
                <ul className="mt-1 space-y-1 text-red-800">
                  {comparison.new_findings.map((f) => (
                    <li key={f.code}>
                      <span className="font-mono">{f.code}</span> — {f.title}
                    </li>
                  ))}
                </ul>
              </div>
              <div className="rounded border border-amber-200 bg-amber-50 p-3">
                <div className="font-semibold text-amber-900">
                  Recurrentes ({comparison.delta_summary.recurring_count})
                </div>
                <ul className="mt-1 space-y-1 text-amber-800">
                  {comparison.recurring_findings.map((f) => (
                    <li key={f.code}>
                      <span className="font-mono">{f.code}</span> — {f.title}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

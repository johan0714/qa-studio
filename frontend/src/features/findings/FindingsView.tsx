import { useEffect, useState } from "react";
import { Info, RefreshCw } from "lucide-react";
import { api } from "../../services/api";
import type { Audit } from "../../types/audit";
import type {
  Finding,
  FindingDetail,
  FindingSeverity,
  FindingStatus,
} from "../../types/finding";
import type { Project } from "../../types/project";
import type { User } from "../../types/system";

const SEVERITY_BADGE: Record<FindingSeverity, string> = {
  critical: "border-red-300 bg-red-50 text-red-800",
  high: "border-orange-300 bg-orange-50 text-orange-800",
  medium: "border-amber-300 bg-amber-50 text-amber-800",
  low: "border-slate-300 bg-slate-50 text-slate-700",
};

const STATUS_OPTIONS: Array<{ value: FindingStatus; label: string }> = [
  { value: "open", label: "Abierto" },
  { value: "in_progress", label: "En corrección" },
  { value: "fixed", label: "Corregido" },
  { value: "verified", label: "Verificado" },
  { value: "discarded", label: "Descartado" },
];

export function FindingsView({ user }: { user: User | null }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [audits, setAudits] = useState<Audit[]>([]);
  const [projectFilter, setProjectFilter] = useState("");
  const [auditFilter, setAuditFilter] = useState("");
  const [findings, setFindings] = useState<Finding[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<FindingDetail | null>(null);
  const [severityFilter, setSeverityFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    Promise.all([api.listProjects(), api.listAudits()])
      .then(([p, a]) => {
        setProjects(p);
        setAudits(a);
      })
      .catch(() => {});
  }, [user]);

  async function loadFindings() {
    if (!user) return;
    setError(null);
    try {
      const items = await api.listFindings({
        project_id: projectFilter || undefined,
        audit_id: auditFilter || undefined,
        severity: severityFilter || undefined,
        status: statusFilter || undefined,
      });
      setFindings(items);
      if (items.length > 0 && !items.some((i) => i.id === selectedId)) {
        setSelectedId(items[0].id);
      } else if (items.length === 0) {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando hallazgos.");
    }
  }

  useEffect(() => {
    void loadFindings();
  }, [user, projectFilter, auditFilter, severityFilter, statusFilter]);

  useEffect(() => {
    if (selectedId) {
      api
        .getFindingDetail(selectedId)
        .then(setDetail)
        .catch((err) => setError(err instanceof Error ? err.message : "Error cargando detalle."));
    }
  }, [selectedId]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en <strong>Acceso y sesión</strong> para consultar hallazgos y evidencias.
      </div>
    );
  }

  async function handleStatusChange(nextStatus: FindingStatus) {
    if (!detail) return;
    setError(null);
    try {
      const updated = await api.updateFindingStatus(detail.finding.id, nextStatus);
      setFindings((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
      setDetail({ ...detail, finding: updated });
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo actualizar el estado.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={projectFilter}
            onChange={(e) => {
              setProjectFilter(e.target.value);
              setAuditFilter("");
            }}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
          >
            <option value="">Todos los proyectos</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <select
            value={auditFilter}
            onChange={(e) => setAuditFilter(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs"
          >
            <option value="">Todas las auditorías</option>
            {audits
              .filter((a) => !projectFilter || a.project_id === projectFilter)
              .map((a) => (
                <option key={a.id} value={a.id}>
                  {a.branch} · {a.commit_sha ? a.commit_sha.slice(0, 7) : a.id.slice(0, 7)}
                </option>
              ))}
          </select>
          <select
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
          >
            <option value="">Todas las gravedades</option>
            <option value="critical">Crítica</option>
            <option value="high">Alta</option>
            <option value="medium">Media</option>
            <option value="low">Baja</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
          >
            <option value="">Todos los estados</option>
            {STATUS_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          onClick={() => void loadFindings()}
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

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="overflow-hidden rounded-md border border-slate-200 bg-white lg:col-span-5">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
              <tr>
                <th className="px-3 py-2">Código / Título</th>
                <th className="px-3 py-2">Gravedad</th>
                <th className="px-3 py-2">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {findings.length === 0 ? (
                <tr>
                  <td colSpan={3} className="px-3 py-6 text-center text-slate-500">
                    No hay hallazgos registrados para estos filtros.
                  </td>
                </tr>
              ) : (
                findings.map((f) => (
                  <tr
                    key={f.id}
                    onClick={() => setSelectedId(f.id)}
                    className={`cursor-pointer hover:bg-slate-50 ${
                      f.id === selectedId ? "bg-slate-100" : ""
                    }`}
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-mono text-[11px] font-semibold text-slate-700">
                        {f.code}
                      </div>
                      <div className="text-slate-900">{f.title}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${SEVERITY_BADGE[f.severity]}`}
                      >
                        {f.severity}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-slate-600">{f.status}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="rounded-md border border-slate-200 bg-white p-4 lg:col-span-7">
          {!detail ? (
            <div className="text-xs text-slate-500">Selecciona un hallazgo para ver su evidencia.</div>
          ) : (
            <div className="space-y-4 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3">
                <div>
                  <div className="font-mono text-[11px] text-slate-500">
                    {detail.finding.code} · {detail.finding.finding_kind} · módulo{" "}
                    {detail.finding.module}
                  </div>
                  <h2 className="mt-0.5 text-sm font-semibold text-slate-900">
                    {detail.finding.title}
                  </h2>
                </div>
                <select
                  value={detail.finding.status}
                  onChange={(e) => void handleStatusChange(e.target.value as FindingStatus)}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium"
                >
                  {STATUS_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <p className="text-slate-700">{detail.finding.description}</p>

              <div className="rounded border border-sky-200 bg-sky-50 p-3">
                <div className="flex items-center gap-1.5 font-semibold text-sky-900">
                  <Info className="h-3.5 w-3.5 shrink-0" />
                  Explicación en lenguaje sencillo
                </div>
                <p className="mt-1 leading-relaxed text-sky-950">
                  {detail.finding.plain_explanation}
                </p>
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded border border-slate-200 bg-slate-50 p-3">
                  <div className="font-semibold text-slate-700">Resultado esperado</div>
                  <div className="mt-1 text-slate-600">
                    {detail.finding.expected_result || "—"}
                  </div>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-3">
                  <div className="font-semibold text-slate-700">Resultado obtenido</div>
                  <div className="mt-1 text-slate-600">{detail.finding.actual_result || "—"}</div>
                </div>
              </div>

              {detail.finding.suggested_fix && (
                <div className="rounded border border-emerald-200 bg-emerald-50 p-3">
                  <div className="font-semibold text-emerald-900">Cómo solucionarlo</div>
                  <div className="mt-1 text-emerald-950">{detail.finding.suggested_fix}</div>
                </div>
              )}

              {detail.finding.repro_steps && (
                <div>
                  <div className="font-semibold text-slate-700">Pasos para reproducir</div>
                  <pre className="mt-1 whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-2.5 font-mono text-[11px]">
                    {detail.finding.repro_steps}
                  </pre>
                </div>
              )}

              {detail.finding.technical_log_redacted && (
                <div>
                  <div className="font-semibold text-slate-700">Registro técnico (redactado)</div>
                  <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded border border-slate-200 bg-slate-900 p-2.5 font-mono text-[11px] text-slate-100">
                    {detail.finding.technical_log_redacted}
                  </pre>
                </div>
              )}

              <div>
                <div className="font-semibold text-slate-700">
                  Evidencias vinculadas ({detail.evidences.length})
                </div>
                {detail.evidences.length === 0 ? (
                  <p className="mt-1 text-slate-500">Sin archivos de evidencia adjuntos.</p>
                ) : (
                  <ul className="mt-1 space-y-1">
                    {detail.evidences.map((ev) => (
                      <li
                        key={ev.id}
                        className="flex items-center justify-between rounded border border-slate-200 px-2.5 py-1.5 font-mono text-[11px]"
                      >
                        <span>
                          {ev.evidence_type} ({ev.size_bytes} B)
                        </span>
                        <span className="text-slate-500">SHA256: {ev.sha256_hash.slice(0, 12)}…</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

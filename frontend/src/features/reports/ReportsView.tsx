import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { api } from "../../services/api";
import type { AuditReport, AuditVerdict, QualityGateResponse } from "../../types/report";
import type { User } from "../../types/system";

const VERDICT_META: Record<
  AuditVerdict,
  { label: string; badgeClass: string; icon: typeof CheckCircle2 }
> = {
  approved: {
    label: "APROBADO",
    badgeClass: "border-emerald-300 bg-emerald-50 text-emerald-900",
    icon: CheckCircle2,
  },
  approved_with_conditions: {
    label: "APROBADO CON CONDICIONES",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    icon: AlertTriangle,
  },
  not_approved: {
    label: "NO APROBADO",
    badgeClass: "border-red-300 bg-red-50 text-red-900",
    icon: XCircle,
  },
};

export function ReportsView({ user }: { user: User | null }) {
  const [reports, setReports] = useState<AuditReport[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [gate, setGate] = useState<QualityGateResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function loadReports() {
    if (!user) return;
    setError(null);
    try {
      const items = await api.listReports();
      setReports(items);
      if (items.length > 0 && !items.some((r) => r.id === selectedId)) {
        setSelectedId(items[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando informes.");
    }
  }

  const selected = reports.find((r) => r.id === selectedId) ?? null;

  useEffect(() => {
    void loadReports();
  }, [user]);

  useEffect(() => {
    if (!user || !selected) {
      setGate(null);
      return;
    }
    let cancelled = false;
    api
      .getQualityGate(selected.audit_id)
      .then((res) => {
        if (!cancelled) setGate(res);
      })
      .catch(() => {
        if (!cancelled) setGate(null);
      });
    return () => {
      cancelled = true;
    };
  }, [user, selected]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en <strong>Acceso y sesión</strong> para consultar los informes técnicos.
      </div>
    );
  }

  async function handleRegenerate(auditId: string) {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.generateReport(auditId);
      setReports((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      try {
        setGate(await api.getQualityGate(auditId));
      } catch {
        setGate(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error recalculando informe.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDownloadPdf(report: AuditReport) {
    setError(null);
    try {
      const blob = await api.downloadReportPdf(report.audit_id);
      const safeName =
        report.summary_json.project.name.replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_|_$/g, "") ||
        "proyecto";
      const shortSha = (report.summary_json.project.commit_sha || report.audit_id).slice(0, 7);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `QA_Studio_${safeName}_${shortSha}.pdf`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error exportando PDF.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500">
          Informes técnicos consolidados con exportación directa a PDF.
        </p>
        <button
          type="button"
          onClick={() => void loadReports()}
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
        <div className="overflow-x-auto rounded-md border border-slate-200 bg-white lg:col-span-4">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
              <tr>
                <th className="px-3 py-2">Proyecto</th>
                <th className="px-3 py-2">Dictamen</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {reports.length === 0 ? (
                <tr>
                  <td colSpan={2} className="px-3 py-6 text-center text-slate-500">
                    Genera un informe desde la vista de Auditorías.
                  </td>
                </tr>
              ) : (
                reports.map((r) => {
                  const meta = VERDICT_META[r.verdict];
                  return (
                    <tr
                      key={r.id}
                      onClick={() => setSelectedId(r.id)}
                      className={`cursor-pointer hover:bg-slate-50 ${
                        r.id === selectedId
                          ? "border-l-4 border-l-slate-900 bg-slate-100"
                          : "border-l-4 border-l-transparent"
                      }`}
                    >
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-slate-900">
                          {r.summary_json.project.name}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500">
                          {r.summary_json.project.branch}{" "}
                          {r.summary_json.project.commit_sha
                            ? `· ${r.summary_json.project.commit_sha.slice(0, 7)}`
                            : ""}
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${meta.badgeClass}`}
                        >
                          {meta.label}
                        </span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <div className="rounded-md border border-slate-200 bg-white p-5 lg:col-span-8">
          {!selected ? (
            <div className="text-xs text-slate-500">Selecciona un informe para revisarlo.</div>
          ) : (
            (() => {
              const s = selected.summary_json;
              const meta = VERDICT_META[selected.verdict];
              const VerdictIcon = meta.icon;
              return (
                <div className="space-y-5 text-xs">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
                    <div>
                      <h2 className="text-base font-semibold text-slate-900">
                        Informe técnico — {s.project.name}
                      </h2>
                      <p className="font-mono text-[11px] text-slate-500">
                        {s.project.repository || "Sin repositorio"} · rama {s.project.branch} ·
                        commit {s.project.commit_sha || "N/A"}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded border px-3 py-1.5 font-mono text-xs font-semibold ${meta.badgeClass}`}
                      >
                        <VerdictIcon className="h-4 w-4" />
                        {meta.label}
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRegenerate(selected.audit_id)}
                        className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                      >
                        <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                        Recalcular
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDownloadPdf(selected)}
                        className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        <Download className="h-3.5 w-3.5" />
                        PDF ({s.project.name})
                      </button>
                    </div>
                  </div>

                  <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-slate-700">
                    <strong>Motivo del dictamen:</strong> {s.verdict_reason}
                  </div>

                  {gate && (
                    <div
                      data-testid="quality-gate-panel"
                      className={`rounded border px-3 py-2.5 ${
                        gate.passed
                          ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                          : gate.gate_status === "INCOMPLETE"
                            ? "border-amber-200 bg-amber-50 text-amber-900"
                            : "border-red-200 bg-red-50 text-red-900"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 font-semibold">
                          <ShieldCheck className="h-4 w-4" />
                          Quality Gate: <span className="font-mono">{gate.gate_status}</span> (
                          {gate.passed ? "RELEASE PERMITIDO" : "BLOQUEADO"})
                        </span>
                        <span className="font-mono text-[11px] opacity-80">
                          política: {gate.policy_profile} · entorno: {gate.environment}
                        </span>
                      </div>
                      {gate.blocking_reasons.length > 0 && (
                        <ul className="mt-1.5 list-disc pl-5 text-[11px]">
                          {gate.blocking_reasons.map((reason) => (
                            <li key={reason}>{reason}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
                    {s.disclaimer}
                  </div>

                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                    {(
                      [
                        ["Planificadas", s.test_matrix.planned],
                        ["Ejecutadas", s.test_matrix.executed],
                        ["Aprobadas", s.test_matrix.passed],
                        ["Fallidas", s.test_matrix.failed],
                        ["Evidencias", s.evidences_count],
                      ] as const
                    ).map(([label, val]) => (
                      <div key={label} className="rounded border border-slate-200 p-2.5">
                        <div className="text-[11px] text-slate-500">{label}</div>
                        <div className="mt-0.5 font-mono text-base font-semibold text-slate-900">
                          {val}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div>
                    <h3 className="mb-2 font-semibold text-slate-800">
                      Hallazgos ({s.findings_summary.total})
                    </h3>
                    {s.findings_summary.items.length === 0 ? (
                      <p className="text-slate-500">No se registraron hallazgos en esta auditoría.</p>
                    ) : (
                      <table className="w-full text-left">
                        <thead className="border-y border-slate-200 bg-slate-50 text-slate-500">
                          <tr>
                            <th className="px-2 py-1.5">Código</th>
                            <th className="px-2 py-1.5">Gravedad</th>
                            <th className="px-2 py-1.5">Tipo</th>
                            <th className="px-2 py-1.5">Título</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-200">
                          {s.findings_summary.items.map((item) => (
                            <tr key={item.code}>
                              <td className="px-2 py-2 align-top font-mono font-medium">
                                {item.code}
                              </td>
                              <td className="px-2 py-2 align-top font-mono uppercase">
                                {item.severity}
                              </td>
                              <td className="px-2 py-2 align-top font-mono">{item.kind}</td>
                              <td className="px-2 py-2 align-top">
                                <div className="font-medium text-slate-900">{item.title}</div>
                                {item.plain_explanation && (
                                  <div className="mt-1 text-[11px] leading-relaxed text-slate-600">
                                    {item.plain_explanation}
                                  </div>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>

                  {s.not_executed_sections_note.length > 0 && (
                    <div>
                      <h3 className="mb-1 font-semibold text-slate-800">
                        Secciones / fases no ejecutadas (declaradas explícitamente)
                      </h3>
                      <p className="text-slate-600">{s.not_executed_sections_note.join(" · ")}</p>
                    </div>
                  )}
                </div>
              );
            })()
          )}
        </div>
      </div>
    </div>
  );
}

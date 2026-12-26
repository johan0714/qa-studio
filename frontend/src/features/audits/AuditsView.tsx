import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Download,
  FileText,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api } from "../../services/api";
import type { Audit, AuditDetail, PhaseStatus } from "../../types/audit";
import type { Project } from "../../types/project";
import type { AuditProgress } from "../../types/report";
import type { User } from "../../types/system";

type DetailTab = "phases" | "functionalities" | "plan" | "events";

const PHASE_BADGE: Record<PhaseStatus, string> = {
  completed: "border-emerald-200 bg-emerald-50 text-emerald-800",
  running: "border-blue-200 bg-blue-50 text-blue-800",
  failed: "border-red-200 bg-red-50 text-red-800",
  skipped: "border-amber-200 bg-amber-50 text-amber-800",
  pending: "border-slate-200 bg-slate-50 text-slate-600",
  not_in_scope: "border-slate-200 bg-white text-slate-400",
};

export function AuditsView({ user }: { user: User | null }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [audits, setAudits] = useState<Audit[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<AuditDetail | null>(null);
  const [progress, setProgress] = useState<AuditProgress | null>(null);
  const [tab, setTab] = useState<DetailTab>("phases");
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [showCreate, setShowCreate] = useState(false);
  const [projectId, setProjectId] = useState("");
  const [auditType, setAuditType] = useState("complete");
  const [branch, setBranch] = useState("");
  const [timeoutSec, setTimeoutSec] = useState("600");
  const [allowPlanWithoutSandbox, setAllowPlanWithoutSandbox] = useState(false);

  async function refreshAll() {
    if (!user) return;
    setError(null);
    try {
      const [projs, auds] = await Promise.all([api.listProjects(), api.listAudits()]);
      setProjects(projs);
      setAudits(auds);
      if (projs.length > 0 && !projectId) {
        setProjectId(projs[0].id);
        setBranch(projs[0].target_branch);
      }
      if (auds.length > 0 && !selectedId) {
        setSelectedId(auds[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando auditorías.");
    }
  }

  async function loadDetail(id: string) {
    try {
      const [det, prog] = await Promise.all([api.getAuditDetail(id), api.getAuditProgress(id)]);
      setDetail(det);
      setProgress(prog);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando detalle de auditoría.");
    }
  }

  useEffect(() => {
    void refreshAll();
  }, [user]);

  useEffect(() => {
    if (selectedId) {
      void loadDetail(selectedId);
    }
  }, [selectedId]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en <strong>Acceso y sesión</strong> para crear y supervisar auditorías.
      </div>
    );
  }

  const projectNameById = new Map(projects.map((p) => [p.id, p.name]));

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!projectId) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createAudit({
        project_id: projectId,
        audit_type: auditType,
        branch: branch.trim() || undefined,
        timeout_seconds: Number(timeoutSec) || 600,
        allow_plan_without_sandbox: allowPlanWithoutSandbox,
      });
      setAudits((prev) => [created.audit, ...prev]);
      setSelectedId(created.audit.id);
      setDetail(created);
      setShowCreate(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear la auditoría.");
    } finally {
      setBusy(false);
    }
  }

  async function handleAction(action: "plan" | "execute" | "confirm" | "pause" | "resume" | "cancel") {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const updated =
        action === "plan"
          ? await api.runAuditPlanning(detail.audit.id)
          : action === "execute"
            ? await api.runAuditExecution(detail.audit.id)
            : action === "confirm"
              ? await api.confirmAuditRules(detail.audit.id)
              : action === "pause"
                ? await api.pauseAudit(detail.audit.id)
                : action === "resume"
                  ? await api.resumeAudit(detail.audit.id)
                  : await api.cancelAudit(detail.audit.id);
      setDetail(updated);
      setProgress(await api.getAuditProgress(updated.audit.id));
      setAudits((prev) => prev.map((a) => (a.id === updated.audit.id ? updated.audit : a)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error ejecutando acción.");
    } finally {
      setBusy(false);
    }
  }

  async function handleGenerateReport() {
    if (!detail) return;
    setBusy(true);
    setError(null);
    setInfoMsg(null);
    try {
      const rep = await api.generateReport(detail.audit.id);
      await loadDetail(detail.audit.id);
      setInfoMsg(`Informe generado (${rep.verdict.toUpperCase()}). Consúltalo en la sección Informes.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo generar el informe.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDownloadLogs() {
    if (!detail) return;
    try {
      const text = await api.downloadAuditLogs(detail.audit.id);
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `qa-studio-audit-${detail.audit.id.slice(0, 8)}.log`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error descargando registros.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500">
          Orquestación de auditorías (F1–F4 en Hito 3). Sin porcentajes ficticios ni fases simuladas.
        </p>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void refreshAll()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Recargar
          </button>
          <button
            type="button"
            disabled={projects.length === 0}
            onClick={() => setShowCreate((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            Nueva auditoría
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      )}
      {infoMsg && (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {infoMsg}
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="grid gap-3 rounded-md border border-slate-200 bg-white p-4 md:grid-cols-2"
        >
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Proyecto</label>
            <select
              value={projectId}
              onChange={(e) => {
                setProjectId(e.target.value);
                const proj = projects.find((p) => p.id === e.target.value);
                if (proj) setBranch(proj.target_branch);
              }}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Tipo de auditoría</label>
            <select
              value={auditType}
              onChange={(e) => setAuditType(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm"
            >
              <option value="complete">Completa</option>
              <option value="functional">Funcional</option>
              <option value="technical">Técnica</option>
              <option value="security">Seguridad</option>
              <option value="regression">Regresión</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Rama</label>
            <input
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Tiempo máximo (segundos)
            </label>
            <input
              type="number"
              min={30}
              max={3600}
              value={timeoutSec}
              onChange={(e) => setTimeoutSec(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
            />
          </div>
          <label className="flex items-center gap-2 text-xs text-slate-600 md:col-span-2">
            <input
              type="checkbox"
              checked={allowPlanWithoutSandbox}
              onChange={(e) => setAllowPlanWithoutSandbox(e.target.checked)}
            />
            Permitir generar plan F4 omitiendo F3 si este host no tiene sandbox Linux (nunca ejecuta código sin sandbox)
          </label>
          <div className="flex justify-end gap-2 md:col-span-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
            >
              Crear auditoría
            </button>
          </div>
        </form>
      )}

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="overflow-x-auto rounded-md border border-slate-200 bg-white lg:col-span-4">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
              <tr>
                <th className="px-3 py-2">Proyecto / Rama</th>
                <th className="px-3 py-2">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {audits.length === 0 ? (
                <tr>
                  <td colSpan={2} className="px-3 py-6 text-center text-slate-500">
                    Sin auditorías registradas.
                  </td>
                </tr>
              ) : (
                audits.map((a) => (
                  <tr
                    key={a.id}
                    onClick={() => setSelectedId(a.id)}
                    className={`cursor-pointer hover:bg-slate-50 ${
                      a.id === selectedId ? "bg-slate-100" : ""
                    }`}
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-slate-900">
                        {projectNameById.get(a.project_id) ?? a.project_id.slice(0, 8)}
                      </div>
                      <div className="font-mono text-[11px] text-slate-500">
                        {a.branch} {a.commit_sha ? `· ${a.commit_sha.slice(0, 7)}` : ""}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px]">{a.status}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="rounded-md border border-slate-200 bg-white lg:col-span-8">
          {!detail ? (
            <div className="p-6 text-xs text-slate-500">Selecciona una auditoría para inspeccionar.</div>
          ) : (
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
                <div>
                  <div className="text-sm font-semibold text-slate-900">
                    {projectNameById.get(detail.audit.project_id) ?? "Proyecto"} ·{" "}
                    <span className="font-mono text-xs">{detail.audit.branch}</span>
                  </div>
                  <div className="font-mono text-[11px] text-slate-500">
                    Estado: {detail.audit.status} · Commit:{" "}
                    {detail.audit.commit_sha ? detail.audit.commit_sha.slice(0, 10) : "pendiente"}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy || detail.audit.status === "cancelled"}
                    onClick={() => void handleAction("plan")}
                    className="inline-flex items-center gap-1 rounded bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                  >
                    <Play className="h-3.5 w-3.5" />
                    Ejecutar F1–F4
                  </button>
                  <button
                    type="button"
                    disabled={
                      busy ||
                      detail.audit.status === "cancelled" ||
                      detail.test_cases.length === 0
                    }
                    title={
                      detail.test_cases.length === 0
                        ? "Primero completa F1–F4 para generar el plan de pruebas antes de ejecutar F5–F10."
                        : "Ejecutar pruebas aisladas en el Runner (F5–F10)"
                    }
                    onClick={() => void handleAction("execute")}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <Play className="h-3.5 w-3.5" />
                    Ejecutar F5–F10
                  </button>
                  {detail.audit.status === "awaiting_confirmation" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleAction("confirm")}
                      className="inline-flex items-center gap-1 rounded border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-800"
                    >
                      <ShieldCheck className="h-3.5 w-3.5" />
                      Confirmar reglas
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleGenerateReport()}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <FileText className="h-3.5 w-3.5" />
                    Generar informe
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDownloadLogs()}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Logs
                  </button>
                  {(detail.audit.status === "queued" || detail.audit.status === "running") && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleAction("pause")}
                      className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-xs font-medium text-amber-800"
                    >
                      <Pause className="h-3.5 w-3.5" />
                      Pausar
                    </button>
                  )}
                  {detail.audit.status === "paused" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleAction("resume")}
                      className="inline-flex items-center gap-1 rounded border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-800"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Reanudar
                    </button>
                  )}
                  {detail.audit.status !== "cancelled" && detail.audit.status !== "completed" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleAction("cancel")}
                      className="inline-flex items-center gap-1 rounded border border-red-200 px-2.5 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50"
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Cancelar
                    </button>
                  )}
                </div>
              </div>

              {progress && (
                <div className="grid grid-cols-3 gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-[11px] sm:grid-cols-6">
                  <div>
                    <div className="text-slate-500">Avance real</div>
                    <div className="font-mono font-semibold text-slate-900">
                      {progress.progress_percent !== null ? `${progress.progress_percent}%` : "Sin plan"}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Ejecutadas</div>
                    <div className="font-mono font-semibold text-slate-900">
                      {progress.executed_tests}/{progress.planned_tests}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Aprobadas</div>
                    <div className="font-mono font-semibold text-emerald-700">
                      {progress.passed_tests}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Fallidas</div>
                    <div className="font-mono font-semibold text-red-700">
                      {progress.failed_tests}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Hallazgos</div>
                    <div className="font-mono font-semibold text-slate-900">
                      {progress.findings_count} ({progress.critical_findings_count} crít.)
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Duración</div>
                    <div className="font-mono font-semibold text-slate-900">
                      {progress.elapsed_seconds}s
                    </div>
                  </div>
                </div>
              )}

              {(() => {
                const failedEvent = [...detail.events]
                  .reverse()
                  .find((ev) => ev.event_type === "phase.failed" || ev.level === "error");
                const hasFailedPhase =
                  detail.audit.status === "failed" ||
                  detail.phases.some((ph) => ph.status === "failed");
                if (!hasFailedPhase && detail.test_cases.length > 0) return null;
                if (hasFailedPhase) {
                  return (
                    <div
                      role="alert"
                      className="border-b border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-800"
                    >
                      <div className="font-semibold">
                        Auditoría detenida por error en una fase
                        {detail.test_cases.length === 0
                          ? " — F5–F10 permanecerá deshabilitado hasta completar F1–F4 con plan de pruebas."
                          : "."}
                      </div>
                      {failedEvent && (
                        <div className="mt-0.5 font-mono text-[11px] text-red-700">
                          [F{failedEvent.phase_number}] {failedEvent.message}
                        </div>
                      )}
                    </div>
                  );
                }
                return (
                  <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800">
                    Sin plan de pruebas generado todavía. Ejecuta <strong>Ejecutar F1–F4</strong>{" "}
                    para habilitar <strong>Ejecutar F5–F10</strong>.
                  </div>
                );
              })()}

              <div className="flex border-b border-slate-200 px-4">
                {(
                  [
                    ["phases", `Fases (${detail.phases.length})`],
                    ["functionalities", `Funcionalidades (${detail.functionalities.length})`],
                    ["plan", `Plan (${detail.test_cases.length})`],
                    ["events", `Registro (${detail.events.length})`],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    onClick={() => setTab(id)}
                    className={`border-b-2 px-3 py-2 text-xs font-medium ${
                      tab === id
                        ? "border-slate-900 text-slate-900"
                        : "border-transparent text-slate-500 hover:text-slate-800"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="overflow-x-auto p-4">
                {tab === "phases" && (
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                      <tr>
                        <th className="px-3 py-2">#</th>
                        <th className="px-3 py-2">Fase</th>
                        <th className="px-3 py-2">Estado</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {detail.phases.map((ph) => (
                        <tr key={ph.id}>
                          <td className="px-3 py-2 font-mono text-slate-500">F{ph.phase_number}</td>
                          <td className="px-3 py-2 font-medium text-slate-800">{ph.name}</td>
                          <td className="px-3 py-2">
                            <span
                              className={`rounded border px-2 py-0.5 font-mono text-[11px] ${PHASE_BADGE[ph.status]}`}
                            >
                              {ph.status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}

                {tab === "functionalities" && (
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                      <tr>
                        <th className="px-3 py-2">Módulo</th>
                        <th className="px-3 py-2">Funcionalidad</th>
                        <th className="px-3 py-2">Origen</th>
                        <th className="px-3 py-2">Resultado</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {detail.functionalities.map((f) => (
                        <tr key={f.id}>
                          <td className="px-3 py-2 font-mono text-slate-500">{f.module}</td>
                          <td className="px-3 py-2 font-medium text-slate-800">
                            {f.name} {f.is_critical ? "(Crítica)" : ""}
                          </td>
                          <td className="px-3 py-2 font-mono text-[11px]">{f.origin}</td>
                          <td className="px-3 py-2 font-mono text-[11px]">{f.result}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}

                {tab === "plan" && (
                  <div className="space-y-2">
                    {detail.test_cases.map((tc) => (
                      <div key={tc.id} className="rounded border border-slate-200 p-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-slate-900">{tc.title}</span>
                          <span className="font-mono text-[11px] text-slate-500">
                            {tc.runner_type} · {tc.category}
                          </span>
                        </div>
                        <div className="mt-1 text-slate-600">Esperado: {tc.expected_result}</div>
                        {tc.requires_rule_confirmation && (
                          <div className="mt-1 inline-flex items-center gap-1 text-[11px] font-medium text-amber-800">
                            <CheckCircle2 className="h-3 w-3" />
                            {tc.rule_confirmed
                              ? "Regla confirmada"
                              : "Requiere confirmación de regla de negocio"}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {tab === "events" && (
                  <div className="space-y-1.5 font-mono text-xs">
                    {detail.events.map((ev) => (
                      <div key={ev.id} className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                        <span className="text-slate-400">[F{ev.phase_number}]</span>{" "}
                        <span className="font-semibold text-slate-700">{ev.event_type}</span> —{" "}
                        <span>{ev.message}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

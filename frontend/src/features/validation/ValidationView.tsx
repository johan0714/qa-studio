import { useEffect, useState } from "react";
import { Play, RefreshCw } from "lucide-react";
import { api } from "../../services/api";
import type { User } from "../../types/system";

export interface ValidationRunItem {
  id: string;
  engine_version: string;
  seed_app_version: string;
  seeded_bugs_total: number;
  detected_true_positives: number;
  missed_false_negatives: number;
  false_positives: number;
  metrics_json: {
    precision: number;
    recall: number;
    details: Array<{
      id: string;
      kind: string;
      detected?: boolean;
      false_positive?: boolean;
      expected: string;
      actual: string;
    }>;
  };
  executed_at: string;
}

export function ValidationView({ user }: { user: User | null }) {
  const [runs, setRuns] = useState<ValidationRunItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function loadRuns() {
    if (!user) return;
    setError(null);
    try {
      const items = await api.listValidationRuns();
      setRuns(items);
      if (items.length > 0 && !selectedId) setSelectedId(items[0].id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando historial de validación.");
    }
  }

  useEffect(() => {
    void loadRuns();
  }, [user]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en <strong>Acceso y sesión</strong> para ejecutar la validación del auditor.
      </div>
    );
  }

  async function handleRun() {
    setBusy(true);
    setError(null);
    try {
      const created = await api.runValidationBench();
      setRuns((prev) => [created, ...prev]);
      setSelectedId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error ejecutando validación.");
    } finally {
      setBusy(false);
    }
  }

  const selected = runs.find((r) => r.id === selectedId) ?? null;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500">
          Sección 15: medición del propio auditor contra <span className="font-mono">validation_app</span>{" "}
          (5 errores sembrados + 2 controles sanos).
        </p>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void loadRuns()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Recargar
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleRun()}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {busy ? "Ejecutando..." : "Ejecutar validación"}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="overflow-x-auto rounded-md border border-slate-200 bg-white lg:col-span-5">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
              <tr>
                <th className="px-3 py-2">Motor</th>
                <th className="px-3 py-2">TP / FN / FP</th>
                <th className="px-3 py-2">Recall</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {runs.length === 0 ? (
                <tr>
                  <td colSpan={3} className="px-3 py-6 text-center text-slate-500">
                    Sin mediciones registradas todavía.
                  </td>
                </tr>
              ) : (
                runs.map((r) => (
                  <tr
                    key={r.id}
                    onClick={() => setSelectedId(r.id)}
                    className={`cursor-pointer hover:bg-slate-50 ${
                      r.id === selectedId ? "bg-slate-100" : ""
                    }`}
                  >
                    <td className="px-3 py-2.5 font-mono text-[11px]">{r.engine_version}</td>
                    <td className="px-3 py-2.5 font-mono text-[11px]">
                      {r.detected_true_positives} / {r.missed_false_negatives} / {r.false_positives}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] font-semibold">
                      {Math.round(r.metrics_json.recall * 100)}%
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="rounded-md border border-slate-200 bg-white p-4 lg:col-span-7">
          {!selected ? (
            <div className="text-xs text-slate-500">Selecciona o ejecuta una medición.</div>
          ) : (
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-4 gap-2">
                <div className="rounded border border-slate-200 p-2.5">
                  <div className="text-slate-500">Detectados (TP)</div>
                  <div className="font-mono text-base font-semibold text-emerald-700">
                    {selected.detected_true_positives}/{selected.seeded_bugs_total}
                  </div>
                </div>
                <div className="rounded border border-slate-200 p-2.5">
                  <div className="text-slate-500">Omitidos (FN)</div>
                  <div className="font-mono text-base font-semibold text-slate-900">
                    {selected.missed_false_negatives}
                  </div>
                </div>
                <div className="rounded border border-slate-200 p-2.5">
                  <div className="text-slate-500">Falsas alarmas (FP)</div>
                  <div className="font-mono text-base font-semibold text-slate-900">
                    {selected.false_positives}
                  </div>
                </div>
                <div className="rounded border border-slate-200 p-2.5">
                  <div className="text-slate-500">Precisión</div>
                  <div className="font-mono text-base font-semibold text-slate-900">
                    {Math.round(selected.metrics_json.precision * 100)}%
                  </div>
                </div>
              </div>

              <table className="w-full text-left">
                <thead className="border-y border-slate-200 bg-slate-50 text-slate-500">
                  <tr>
                    <th className="px-2 py-1.5">Caso</th>
                    <th className="px-2 py-1.5">Tipo</th>
                    <th className="px-2 py-1.5">Esperado</th>
                    <th className="px-2 py-1.5">Obtenido</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {selected.metrics_json.details.map((d) => (
                    <tr key={d.id}>
                      <td className="px-2 py-1.5 font-mono font-medium">{d.id}</td>
                      <td className="px-2 py-1.5 font-mono">{d.kind}</td>
                      <td className="px-2 py-1.5 text-slate-600">{d.expected}</td>
                      <td className="px-2 py-1.5 font-mono">{d.actual}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

import { useEffect, useState } from "react";
import {
  CheckCircle2,
  GitBranch,
  KeyRound,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { api } from "../../services/api";
import type {
  GitHubBranchInfo,
  Project,
  ProjectBusinessRule,
  ProjectEnvVar,
} from "../../types/project";
import type { User } from "../../types/system";

type DetailTab = "config" | "env" | "rules";

export function ProjectsView({ user }: { user: User | null }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [tab, setTab] = useState<DetailTab>("config");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRepo, setNewRepo] = useState("");
  const [newDefaultBranch, setNewDefaultBranch] = useState("main");
  const [newTargetBranch, setNewTargetBranch] = useState("main");
  const [newDescription, setNewDescription] = useState("");
  const [branches, setBranches] = useState<GitHubBranchInfo[]>([]);
  const [resolving, setResolving] = useState(false);

  const [envVars, setEnvVars] = useState<ProjectEnvVar[]>([]);
  const [envKey, setEnvKey] = useState("");
  const [envValue, setEnvValue] = useState("");
  const [envSecret, setEnvSecret] = useState(true);

  const [rules, setRules] = useState<ProjectBusinessRule[]>([]);
  const [ruleModule, setRuleModule] = useState("general");
  const [ruleDesc, setRuleDesc] = useState("");
  const [ruleExpected, setRuleExpected] = useState("");
  const [ruleCritical, setRuleCritical] = useState(false);

  const [editDraft, setEditDraft] = useState<Record<string, string>>({});
  const [missingFields, setMissingFields] = useState<string[]>([]);

  const selected = projects.find((p) => p.id === selectedId) ?? null;

  async function loadProjects() {
    if (!user) return;
    setLoading(true);
    setError(null);
    try {
      const items = await api.listProjects();
      setProjects(items);
      if (items.length > 0 && !selectedId) {
        setSelectedId(items[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudieron cargar los proyectos.");
    } finally {
      setLoading(false);
    }
  }

  async function loadProjectDetails(project: Project) {
    setEditDraft({
      target_branch: project.target_branch,
      language: project.language,
      framework: project.framework,
      app_type: project.app_type,
      database_engine: project.database_engine,
      install_cmd: project.install_cmd,
      run_cmd: project.run_cmd,
      test_cmd: project.test_cmd,
      port: project.port ? String(project.port) : "",
      special_instructions: project.special_instructions,
    });
    const mf = (project.detected_config?.missing_fields as string[] | undefined) ?? [];
    setMissingFields(mf);
    try {
      const [ev, br] = await Promise.all([
        api.listEnvVars(project.id),
        api.listBusinessRules(project.id),
      ]);
      setEnvVars(ev);
      setRules(br);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando detalle del proyecto.");
    }
  }

  useEffect(() => {
    void loadProjects();
  }, [user]);

  useEffect(() => {
    if (selected) {
      void loadProjectDetails(selected);
    }
  }, [selected?.id]);

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Inicia sesión en la sección <strong>Acceso y sesión</strong> para registrar y gestionar
        proyectos.
      </div>
    );
  }

  async function handleResolveRepo() {
    if (!newRepo.trim()) return;
    setResolving(true);
    setError(null);
    setMessage(null);
    try {
      const info = await api.resolveGitHubRepo(newRepo.trim());
      setBranches(info.branches);
      setNewDefaultBranch(info.default_branch);
      setNewTargetBranch(info.default_branch);
      if (!newDescription && info.description) setNewDescription(info.description);
      setMessage(`Repositorio verificado: ${info.owner}/${info.repo} (${info.branches.length} ramas)`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo consultar GitHub.");
    } finally {
      setResolving(false);
    }
  }

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const created = await api.createProject({
        name: newName,
        description: newDescription,
        repository: newRepo,
        default_branch: newDefaultBranch,
        target_branch: newTargetBranch,
      });
      setProjects((prev) => [created, ...prev]);
      setSelectedId(created.id);
      setShowCreate(false);
      setNewName("");
      setNewRepo("");
      setNewDescription("");
      setBranches([]);
      setMessage(`Proyecto "${created.name}" registrado.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el proyecto.");
    }
  }

  async function handleSaveConfig(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    setMessage(null);
    try {
      const updated = await api.updateProject(selected.id, {
        ...editDraft,
        port: editDraft.port ? Number(editDraft.port) : null,
      });
      setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      setMessage("Configuración actualizada.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error guardando configuración.");
    }
  }

  async function handleDetect() {
    if (!selected) return;
    setError(null);
    setMessage(null);
    try {
      const res = await api.detectProject(selected.id);
      setProjects((prev) => prev.map((p) => (p.id === res.project.id ? res.project : p)));
      setMissingFields(res.missing_fields);
      await loadProjectDetails(res.project);
      setMessage(
        `Detección completada en ${res.branch} (${res.commit_sha.slice(0, 7)}). Campos por completar: ${res.missing_fields.length}.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error detectando configuración.");
    }
  }

  async function handleDeleteProject() {
    if (!selected || user?.role !== "admin") return;
    setError(null);
    try {
      await api.deleteProject(selected.id);
      const remaining = projects.filter((p) => p.id !== selected.id);
      setProjects(remaining);
      setSelectedId(remaining[0]?.id ?? null);
      setMessage("Proyecto eliminado.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo eliminar el proyecto.");
    }
  }

  async function handleAddEnvVar(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    try {
      await api.upsertEnvVar(selected.id, {
        key: envKey.trim().toUpperCase(),
        value: envValue,
        is_secret: envSecret,
        is_required: true,
      });
      setEnvKey("");
      setEnvValue("");
      setEnvVars(await api.listEnvVars(selected.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error guardando variable.");
    }
  }

  async function handleAddRule(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    try {
      await api.createBusinessRule(selected.id, {
        module: ruleModule,
        description: ruleDesc,
        expected_behavior: ruleExpected,
        is_critical: ruleCritical,
      });
      setRuleDesc("");
      setRuleExpected("");
      setRuleCritical(false);
      setRules(await api.listBusinessRules(selected.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error guardando regla.");
    }
  }

  async function handleToggleConfirmRule(rule: ProjectBusinessRule) {
    if (!selected) return;
    try {
      await api.updateBusinessRule(selected.id, rule.id, {
        confirmed_by_user: !rule.confirmed_by_user,
      });
      setRules(await api.listBusinessRules(selected.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error actualizando regla.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500">
          Registro de proyectos, ramas de GitHub (solo lectura), variables cifradas y reglas de negocio.
        </p>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void loadProjects()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Recargar
          </button>
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
          >
            <Plus className="h-3.5 w-3.5" />
            Nuevo proyecto
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      )}
      {message && (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {message}
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreateProject}
          className="grid gap-3 rounded-md border border-slate-200 bg-white p-4 md:grid-cols-2"
        >
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Nombre</label>
            <input
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Repositorio GitHub (URL o owner/repo)
            </label>
            <div className="flex gap-2">
              <input
                value={newRepo}
                onChange={(e) => setNewRepo(e.target.value)}
                placeholder="https://github.com/org/repo"
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
              />
              <button
                type="button"
                onClick={() => void handleResolveRepo()}
                disabled={resolving || !newRepo.trim()}
                className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                {resolving ? "..." : "Ramas"}
              </button>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Rama a analizar</label>
            {branches.length > 0 ? (
              <select
                value={newTargetBranch}
                onChange={(e) => setNewTargetBranch(e.target.value)}
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
              >
                {branches.map((b) => (
                  <option key={b.name} value={b.name}>
                    {b.name} ({b.commit_sha.slice(0, 7)})
                  </option>
                ))}
              </select>
            ) : (
              <input
                value={newTargetBranch}
                onChange={(e) => setNewTargetBranch(e.target.value)}
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
              />
            )}
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Descripción</label>
            <input
              value={newDescription}
              onChange={(e) => setNewDescription(e.target.value)}
              className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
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
              className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
            >
              Guardar proyecto
            </button>
          </div>
        </form>
      )}

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="overflow-hidden rounded-md border border-slate-200 bg-white lg:col-span-5">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2">Proyecto</th>
                <th className="px-4 py-2">Rama</th>
                <th className="px-4 py-2">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {projects.length === 0 ? (
                <tr>
                  <td colSpan={3} className="px-4 py-6 text-center text-xs text-slate-500">
                    No hay proyectos registrados todavía.
                  </td>
                </tr>
              ) : (
                projects.map((p) => (
                  <tr
                    key={p.id}
                    onClick={() => setSelectedId(p.id)}
                    className={`cursor-pointer hover:bg-slate-50 ${
                      p.id === selectedId ? "bg-slate-100" : ""
                    }`}
                  >
                    <td className="px-4 py-2.5">
                      <div className="font-medium text-slate-900">{p.name}</div>
                      <div className="font-mono text-[11px] text-slate-500">
                        {p.repo_owner && p.repo_name ? `${p.repo_owner}/${p.repo_name}` : "Sin repo"}
                      </div>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs text-slate-600">
                      <span className="inline-flex items-center gap-1">
                        <GitBranch className="h-3 w-3" /> {p.target_branch}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-xs">
                      <span
                        className={`rounded border px-2 py-0.5 font-medium ${
                          p.is_configured
                            ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                            : "border-amber-200 bg-amber-50 text-amber-800"
                        }`}
                      >
                        {p.is_configured ? "Configurado" : "Incompleto"}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="rounded-md border border-slate-200 bg-white lg:col-span-7">
          {!selected ? (
            <div className="p-6 text-xs text-slate-500">Selecciona un proyecto para ver su detalle.</div>
          ) : (
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
                <div>
                  <h2 className="text-sm font-semibold text-slate-900">{selected.name}</h2>
                  <p className="font-mono text-[11px] text-slate-500">
                    {selected.repo_owner && selected.repo_name
                      ? `${selected.repo_owner}/${selected.repo_name} · ${selected.target_branch}`
                      : "Repositorio pendiente de configurar"}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleDetect()}
                    disabled={!selected.repo_owner}
                    className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Detectar desde GitHub
                  </button>
                  {user.role === "admin" && (
                    <button
                      type="button"
                      onClick={() => void handleDeleteProject()}
                      className="inline-flex items-center gap-1 rounded border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Eliminar
                    </button>
                  )}
                </div>
              </div>

              <div className="flex border-b border-slate-200 px-4">
                {(
                  [
                    ["config", "Configuración"],
                    ["env", `Variables (${envVars.length})`],
                    ["rules", `Reglas (${rules.length})`],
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

              <div className="p-4">
                {tab === "config" && (
                  <form onSubmit={handleSaveConfig} className="space-y-3">
                    {missingFields.length > 0 && (
                      <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                        Campos que no pudieron detectarse automáticamente:{" "}
                        <span className="font-mono">{missingFields.join(", ")}</span>
                      </div>
                    )}
                    <div className="grid gap-3 md:grid-cols-2">
                      {(
                        [
                          ["target_branch", "Rama a analizar"],
                          ["language", "Lenguaje"],
                          ["framework", "Framework"],
                          ["app_type", "Tipo de aplicación"],
                          ["database_engine", "Base de datos"],
                          ["port", "Puerto"],
                          ["install_cmd", "Comando instalación"],
                          ["run_cmd", "Comando ejecución"],
                          ["test_cmd", "Comando pruebas"],
                        ] as const
                      ).map(([field, label]) => (
                        <div key={field}>
                          <label className="mb-1 block text-xs font-medium text-slate-700">
                            {label}
                          </label>
                          <input
                            value={editDraft[field] ?? ""}
                            onChange={(e) =>
                              setEditDraft((prev) => ({ ...prev, [field]: e.target.value }))
                            }
                            className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
                          />
                        </div>
                      ))}
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-700">
                        Instrucciones especiales
                      </label>
                      <textarea
                        rows={2}
                        value={editDraft.special_instructions ?? ""}
                        onChange={(e) =>
                          setEditDraft((prev) => ({
                            ...prev,
                            special_instructions: e.target.value,
                          }))
                        }
                        className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <button
                      type="submit"
                      className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
                    >
                      Guardar cambios
                    </button>
                  </form>
                )}

                {tab === "env" && (
                  <div className="space-y-4">
                    <form onSubmit={handleAddEnvVar} className="grid gap-2 md:grid-cols-4">
                      <input
                        required
                        placeholder="NOMBRE_VARIABLE"
                        value={envKey}
                        onChange={(e) => setEnvKey(e.target.value)}
                        className="rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs uppercase"
                      />
                      <input
                        required
                        type={envSecret ? "password" : "text"}
                        placeholder="Valor (se cifra en reposo)"
                        value={envValue}
                        onChange={(e) => setEnvValue(e.target.value)}
                        className="rounded border border-slate-300 px-2.5 py-1.5 text-xs md:col-span-2"
                      />
                      <button
                        type="submit"
                        className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
                      >
                        Guardar
                      </button>
                      <label className="flex items-center gap-1.5 text-xs text-slate-600 md:col-span-4">
                        <input
                          type="checkbox"
                          checked={envSecret}
                          onChange={(e) => setEnvSecret(e.target.checked)}
                        />
                        <KeyRound className="h-3.5 w-3.5" /> Tratar como secreto (solo escritura)
                      </label>
                    </form>
                    <table className="w-full text-left text-xs">
                      <thead className="border-y border-slate-200 bg-slate-50 text-slate-500">
                        <tr>
                          <th className="px-3 py-2">Clave</th>
                          <th className="px-3 py-2">Vista</th>
                          <th className="px-3 py-2 text-right">Acción</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {envVars.map((v) => (
                          <tr key={v.id}>
                            <td className="px-3 py-2 font-mono font-medium">{v.key}</td>
                            <td className="px-3 py-2 font-mono text-slate-500">{v.masked_preview}</td>
                            <td className="px-3 py-2 text-right">
                              <button
                                type="button"
                                onClick={() =>
                                  api
                                    .deleteEnvVar(selected.id, v.key)
                                    .then(() => api.listEnvVars(selected.id))
                                    .then(setEnvVars)
                                }
                                className="text-red-600 hover:underline"
                              >
                                Quitar
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {tab === "rules" && (
                  <div className="space-y-4">
                    <form onSubmit={handleAddRule} className="space-y-2">
                      <div className="grid gap-2 md:grid-cols-3">
                        <input
                          required
                          placeholder="Módulo"
                          value={ruleModule}
                          onChange={(e) => setRuleModule(e.target.value)}
                          className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
                        />
                        <input
                          required
                          placeholder="Descripción de la regla"
                          value={ruleDesc}
                          onChange={(e) => setRuleDesc(e.target.value)}
                          className="rounded border border-slate-300 px-2.5 py-1.5 text-xs md:col-span-2"
                        />
                      </div>
                      <input
                        required
                        placeholder="Comportamiento esperado"
                        value={ruleExpected}
                        onChange={(e) => setRuleExpected(e.target.value)}
                        className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
                      />
                      <div className="flex items-center justify-between">
                        <label className="flex items-center gap-1.5 text-xs text-slate-600">
                          <input
                            type="checkbox"
                            checked={ruleCritical}
                            onChange={(e) => setRuleCritical(e.target.checked)}
                          />
                          Funcionalidad crítica
                        </label>
                        <button
                          type="submit"
                          className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
                        >
                          Agregar regla
                        </button>
                      </div>
                    </form>
                    <div className="space-y-2">
                      {rules.map((r) => (
                        <div
                          key={r.id}
                          className="flex items-start justify-between gap-3 rounded border border-slate-200 p-3 text-xs"
                        >
                          <div>
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-slate-500">[{r.module}]</span>
                              <span className="font-medium text-slate-900">{r.description}</span>
                              {r.is_critical && (
                                <span className="rounded border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10px] font-medium text-red-700">
                                  Crítica
                                </span>
                              )}
                            </div>
                            <div className="mt-1 text-slate-600">Esperado: {r.expected_behavior}</div>
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <button
                              type="button"
                              onClick={() => void handleToggleConfirmRule(r)}
                              className={`inline-flex items-center gap-1 rounded border px-2 py-1 font-medium ${
                                r.confirmed_by_user
                                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                                  : "border-slate-300 bg-white text-slate-700"
                              }`}
                            >
                              {r.confirmed_by_user ? (
                                <CheckCircle2 className="h-3.5 w-3.5" />
                              ) : (
                                <ShieldCheck className="h-3.5 w-3.5" />
                              )}
                              {r.confirmed_by_user ? "Confirmada" : "Confirmar"}
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                api
                                  .deleteBusinessRule(selected.id, r.id)
                                  .then(() => api.listBusinessRules(selected.id))
                                  .then(setRules)
                              }
                              className="text-red-600 hover:underline"
                            >
                              Quitar
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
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

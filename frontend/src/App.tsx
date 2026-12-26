import { useEffect, useState } from "react";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  ClipboardCheck,
  Database,
  FileText,
  FolderGit2,
  History,
  Lock,
  LogOut,
  RefreshCw,
  Shield,
  ShieldAlert,
  Terminal,
  Users,
} from "lucide-react";
import { api, getStoredToken, setStoredToken } from "./services/api";
import { AuditsView } from "./features/audits/AuditsView";
import { FindingsView } from "./features/findings/FindingsView";
import { HistoryView } from "./features/history/HistoryView";
import { ProjectsView } from "./features/projects/ProjectsView";
import { ReportsView } from "./features/reports/ReportsView";
import { UsersAdminView } from "./features/users/UsersAdminView";
import { ValidationView } from "./features/validation/ValidationView";
import type { HealthResponse, SystemStatusResponse, User } from "./types/system";

type SectionId =
  | "overview"
  | "projects"
  | "audits"
  | "findings"
  | "reports"
  | "history"
  | "validation"
  | "users"
  | "roadmap"
  | "account";

const NAV_ITEMS: Array<{
  id: SectionId;
  label: string;
  icon: typeof Activity;
  adminOnly?: boolean;
}> = [
  { id: "overview", label: "Estado del sistema", icon: Activity },
  { id: "projects", label: "Proyectos", icon: FolderGit2 },
  { id: "audits", label: "Auditorías", icon: Terminal },
  { id: "findings", label: "Hallazgos", icon: ShieldAlert },
  { id: "reports", label: "Informes", icon: FileText },
  { id: "history", label: "Historial", icon: History },
  { id: "validation", label: "Validación auditor", icon: CheckCircle2 },
  { id: "users", label: "Usuarios", icon: Users, adminOnly: true },
  { id: "roadmap", label: "Módulos y alcance", icon: ClipboardCheck },
  { id: "account", label: "Acceso y sesión", icon: Lock },
];

const MODULE_ROWS = [
  {
    name: "Configuración base y cifrado Fernet",
    milestone: "Hito 0",
    status: "Implementado",
    detail: "Secretos validados en arranque; variables de proyecto cifradas en BD",
  },
  {
    name: "Esquema PostgreSQL (SQLAlchemy 2.0 + Alembic)",
    milestone: "Hito 0",
    status: "Implementado",
    detail: "Migraciones versionadas; owner_id NOT NULL con recuperación auditable",
  },
  {
    name: "Autenticación JWT, Bootstrap atómico y RBAC",
    milestone: "Hito 0",
    status: "Implementado",
    detail: "Registro público cerrado; administración de usuarios desde UI",
  },
  {
    name: "Bitácora de auditoría de plataforma",
    milestone: "Hito 0",
    status: "Implementado",
    detail: "Eventos de seguridad persistidos sin contraseñas ni tokens",
  },
  {
    name: "Registro de proyectos y GitHub (solo lectura)",
    milestone: "Hito 1",
    status: "Implementado",
    detail: "Repos públicos por URL; repos privados requieren configurar GitHub App",
  },
  {
    name: "Autodetección de stack y reglas de negocio",
    milestone: "Hito 1",
    status: "Implementado",
    detail: "PythonWebAdapter y NodeWebAdapter con confirmación obligatoria de reglas",
  },
  {
    name: "Runner aislado independiente (gVisor + allowlist + TAR fail-closed)",
    milestone: "Hito 2",
    status: "Implementado",
    detail: "Servicio separado del Control Plane; ejecución real requiere VM Linux + runsc",
  },
  {
    name: "Motor de auditoría F1–F11 y evidencias SHA-256",
    milestone: "Hitos 3–4",
    status: "Implementado",
    detail: "F1–F4 planificación, F5–F10 pruebas aisladas y análisis estático/UX, F11 cierre",
  },
  {
    name: "Panel de seguimiento, logs y cancelación / pausa",
    milestone: "Hito 5",
    status: "Parcial",
    detail: "Progreso real y descarga de logs en UI; stream SSE disponible en API (/events/stream)",
  },
  {
    name: "Informe final, PDF y Quality Gate por entorno",
    milestone: "Hito 6 / Etapa 2",
    status: "Implementado",
    detail: "Dictamen determinista en servidor (sin aprobación falsa con allow_conditions)",
  },
  {
    name: "App de validación con errores sembrados (5 bugs)",
    milestone: "Hito 7",
    status: "Implementado",
    detail: "Mide TP, FN y FP contra validation_app/seeded_bugs.json",
  },
  {
    name: "Historial y comparación de regresión",
    milestone: "Etapa 2",
    status: "Implementado",
    detail: "Comparación entre auditorías del mismo proyecto",
  },
  {
    name: "AIProvider con sanitizador y registro de consentimiento",
    milestone: "Etapa 2",
    status: "Solo API",
    detail: "Endpoints /api/v1/ai/* implementados; desactivado por defecto y sin vista UI propia",
  },
  {
    name: "Workers Celery para ejecución asíncrona",
    milestone: "Posterior",
    status: "Parcial",
    detail: "Tareas y servicio worker definidos en Compose; la UI invoca ejecución HTTP directa por defecto",
  },
];

function StatusBadge({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-xs font-medium ${
        ok
          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
          : "border-amber-200 bg-amber-50 text-amber-800"
      }`}
    >
      {ok ? <CheckCircle2 className="h-3.5 w-3.5" /> : <AlertCircle className="h-3.5 w-3.5" />}
      {label}
    </span>
  );
}

export function App() {
  const [section, setSection] = useState<SectionId>("overview");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  const [user, setUser] = useState<User | null>(null);
  const [publicRegistrationOpen, setPublicRegistrationOpen] = useState(false);
  const [bootstrapRequired, setBootstrapRequired] = useState(false);
  const [bootstrapTokenConfigured, setBootstrapTokenConfigured] = useState(false);
  const [authMode, setAuthMode] = useState<"login" | "bootstrap">("login");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [bootstrapToken, setBootstrapToken] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [authBusy, setAuthBusy] = useState(false);

  async function refreshRegistrationStatus() {
    try {
      const regStatus = await api.getRegistrationStatus();
      setPublicRegistrationOpen(Boolean(regStatus.public_registration_open));
      const canBootstrap = Boolean(
        regStatus.bootstrap_required && regStatus.bootstrap_token_configured
      );
      setBootstrapRequired(Boolean(regStatus.bootstrap_required));
      setBootstrapTokenConfigured(Boolean(regStatus.bootstrap_token_configured));
      if (!canBootstrap) {
        setAuthMode("login");
      }
    } catch {
      setPublicRegistrationOpen(false);
      setBootstrapRequired(false);
      setBootstrapTokenConfigured(false);
    }
  }

  async function refreshSystem() {
    setLoading(true);
    setLoadError(null);
    try {
      const [h, s] = await Promise.all([api.getHealth(), api.getSystemStatus()]);
      setHealth(h);
      setStatus(s);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "No se pudo conectar con el backend.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refreshSystem();
    void refreshRegistrationStatus();
    if (getStoredToken()) {
      api
        .getMe()
        .then(setUser)
        .catch(() => {
          setStoredToken(null);
          setUser(null);
        });
    }
  }, []);

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    setAuthError(null);
    setAuthBusy(true);
    try {
      const useBootstrap =
        authMode === "bootstrap" && bootstrapRequired && bootstrapTokenConfigured;
      const res = useBootstrap
        ? await api.bootstrapAdmin(email, fullName, password, bootstrapToken)
        : await api.login(email, password);
      setStoredToken(res.access_token);
      setUser(res.user);
      setPassword("");
      setBootstrapToken("");
      if (useBootstrap) {
        setBootstrapRequired(false);
        setAuthMode("login");
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Error de autenticación.");
    } finally {
      setAuthBusy(false);
    }
  }

  function handleLogout() {
    setStoredToken(null);
    setUser(null);
    if (section === "users") {
      setSection("account");
    }
    void refreshRegistrationStatus();
  }

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <aside className="w-64 shrink-0 border-r border-slate-200 bg-white">
        <div className="flex h-16 items-center gap-2.5 border-b border-slate-200 px-5">
          <Shield className="h-5 w-5 text-slate-800" />
          <div>
            <div className="text-sm font-semibold tracking-tight text-slate-900">QA Studio</div>
            <div className="text-[11px] text-slate-500">Laboratorio de auditoría QA</div>
          </div>
        </div>

        <nav className="space-y-1 p-3">
          {NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === "admin").map((item) => {
            const Icon = item.icon;
            const active = section === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                className={`flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-left text-sm font-medium transition-colors ${
                  active
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="mt-6 border-t border-slate-200 px-5 py-4 text-xs text-slate-500">
          <div className="font-medium text-slate-700">Etapa 2</div>
          <ul className="mt-2 space-y-2">
            <li className="text-slate-400">Exportación PDF</li>
            <li className="text-slate-400">Historial y comparación</li>
          </ul>
        </div>
      </aside>

      <div className="flex flex-1 flex-col">
        <header className="flex h-16 items-center justify-between border-b border-slate-200 bg-white px-6">
          <div>
            <h1 className="text-base font-semibold text-slate-900">
              {section === "overview" && "Estado del sistema"}
              {section === "projects" && "Proyectos"}
              {section === "audits" && "Auditorías"}
              {section === "findings" && "Hallazgos y evidencias"}
              {section === "reports" && "Informes técnicos"}
              {section === "history" && "Historial y comparación"}
              {section === "validation" && "Validación del propio auditor"}
              {section === "users" && "Administración de usuarios"}
              {section === "roadmap" && "Módulos y alcance del MVP"}
              {section === "account" && "Acceso y sesión"}
            </h1>
            <p className="text-xs text-slate-500">
              {status ? `${status.milestone} · entorno: ${status.environment}` : "Verificando plano de control"}
            </p>
          </div>
          <div className="flex items-center gap-3">
            {user && (
              <span className="text-xs text-slate-600">
                {user.email} <span className="font-mono text-slate-400">({user.role})</span>
              </span>
            )}
            <button
              type="button"
              onClick={() => void refreshSystem()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Actualizar
            </button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 space-y-6 p-6">
          {loadError && (
            <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
              Error de conexión con el backend: {loadError}
            </div>
          )}

          {section === "overview" && (
            <>
              <section className="overflow-x-auto rounded-md border border-slate-200 bg-white">
                <div className="border-b border-slate-200 px-5 py-3">
                  <h2 className="text-sm font-semibold text-slate-900">Diagnóstico real de componentes</h2>
                </div>
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-5 py-2.5">Componente</th>
                      <th className="px-5 py-2.5">Estado</th>
                      <th className="px-5 py-2.5">Detalle</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    <tr>
                      <td className="px-5 py-3 font-medium">API Plano de Control</td>
                      <td className="px-5 py-3">
                        <StatusBadge
                          ok={health?.status === "ok"}
                          label={health?.status === "ok" ? "Operativo" : "Sin respuesta"}
                        />
                      </td>
                      <td className="px-5 py-3 font-mono text-xs text-slate-600">
                        {health ? `v${health.version}` : "—"}
                      </td>
                    </tr>
                    <tr>
                      <td className="px-5 py-3 font-medium">
                        <span className="inline-flex items-center gap-1.5">
                          <Database className="h-3.5 w-3.5 text-slate-500" /> Base de datos
                        </span>
                      </td>
                      <td className="px-5 py-3">
                        <StatusBadge
                          ok={health?.database === "ok"}
                          label={health?.database === "ok" ? "Conectada" : "Error"}
                        />
                      </td>
                      <td className="px-5 py-3 text-xs text-slate-600">
                        Esquema SQLAlchemy 2.0 + Alembic listo para PostgreSQL 16
                      </td>
                    </tr>
                    <tr>
                      <td className="px-5 py-3 font-medium">Sandbox aislado (Sección 13)</td>
                      <td className="px-5 py-3">
                        <StatusBadge
                          ok={Boolean(status?.sandbox.ready_for_production ?? status?.sandbox.ready)}
                          label={
                            status?.sandbox.ready_for_production
                              ? "Verificado (gVisor)"
                              : "Bloqueado (fail-closed)"
                          }
                        />
                      </td>
                      <td className="px-5 py-3 text-xs text-slate-600">
                        {status
                          ? `Runtime: ${status.sandbox.configured_runtime} · detectado: ${
                              status.sandbox.runtime_detected ? "sí" : "no"
                            } · registrado: ${
                              status.sandbox.runtime_registered ? "sí" : "no"
                            } · probado: ${
                              status.sandbox.runtime_tested ? "sí" : "no"
                            } · ${status.sandbox.note}`
                          : "—"}
                      </td>
                    </tr>
                    <tr>
                      <td className="px-5 py-3 font-medium">GitHub App</td>
                      <td className="px-5 py-3">
                        <StatusBadge
                          ok={Boolean(status?.github_app.configured)}
                          label={status?.github_app.configured ? "Configurada" : "Sin credenciales"}
                        />
                      </td>
                      <td className="px-5 py-3 text-xs text-slate-600">
                        Repositorios públicos por URL; repositorios privados requieren configurar GitHub App (solo lectura)
                      </td>
                    </tr>
                    <tr>
                      <td className="px-5 py-3 font-medium">Proveedor de IA</td>
                      <td className="px-5 py-3">
                        <StatusBadge
                          ok={Boolean(status?.ai_provider.configured)}
                          label={
                            status?.ai_provider.configured
                              ? `Activo (${status.ai_provider.provider})`
                              : "Desactivado"
                          }
                        />
                      </td>
                      <td className="px-5 py-3 text-xs text-slate-600">
                        Requiere sanitización y consentimiento explícito antes de enviar código
                      </td>
                    </tr>
                  </tbody>
                </table>
              </section>
            </>
          )}

          {section === "projects" && <ProjectsView user={user} />}

          {section === "audits" && <AuditsView user={user} />}

          {section === "findings" && <FindingsView user={user} />}

          {section === "reports" && <ReportsView user={user} />}

          {section === "history" && <HistoryView user={user} />}

          {section === "validation" && <ValidationView user={user} />}

          {section === "users" && <UsersAdminView user={user} />}

          {section === "roadmap" && (
            <section className="overflow-x-auto rounded-md border border-slate-200 bg-white">
              <div className="border-b border-slate-200 px-5 py-3">
                <h2 className="text-sm font-semibold text-slate-900">Estado de implementación</h2>
              </div>
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                  <tr>
                    <th scope="col" className="px-5 py-2.5">Módulo</th>
                    <th scope="col" className="px-5 py-2.5">Hito</th>
                    <th scope="col" className="px-5 py-2.5">Estado real</th>
                    <th scope="col" className="px-5 py-2.5">Alcance y limitaciones</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {MODULE_ROWS.map((row) => (
                    <tr key={row.name}>
                      <td className="px-5 py-3 font-medium text-slate-800">{row.name}</td>
                      <td className="px-5 py-3 font-mono text-xs text-slate-500">{row.milestone}</td>
                      <td className="px-5 py-3">
                        <StatusBadge ok={row.status === "Implementado"} label={row.status} />
                      </td>
                      <td className="px-5 py-3 text-xs text-slate-600">{row.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}

          {section === "account" && (
            <section className="max-w-md rounded-md border border-slate-200 bg-white p-6">
              {user ? (
                <div className="space-y-4">
                  <div className="flex items-center gap-2 text-emerald-700">
                    <CheckCircle2 className="h-5 w-5" />
                    <span className="text-sm font-semibold">Sesión activa</span>
                  </div>
                  <dl className="space-y-2 border-y border-slate-200 py-3 text-sm">
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Nombre</dt>
                      <dd className="font-medium">{user.full_name}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Correo</dt>
                      <dd className="font-mono text-xs">{user.email}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Rol</dt>
                      <dd className="font-mono text-xs uppercase">{user.role}</dd>
                    </div>
                  </dl>
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <LogOut className="h-4 w-4" />
                    Cerrar sesión
                  </button>
                </div>
              ) : (
                <form onSubmit={handleAuthSubmit} className="space-y-4">
                  <div className="flex gap-2 border-b border-slate-200 pb-3">
                    <button
                      type="button"
                      onClick={() => {
                        setAuthMode("login");
                        setAuthError(null);
                      }}
                      className={`rounded px-3 py-1.5 text-xs font-medium ${
                        authMode === "login"
                          ? "bg-slate-900 text-white"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      Iniciar sesión
                    </button>
                    {bootstrapRequired && bootstrapTokenConfigured && (
                      <button
                        type="button"
                        onClick={() => {
                          setAuthMode("bootstrap");
                          setAuthError(null);
                        }}
                        className={`rounded px-3 py-1.5 text-xs font-medium ${
                          authMode === "bootstrap"
                            ? "bg-slate-900 text-white"
                            : "bg-slate-100 text-slate-600"
                        }`}
                      >
                        Bootstrap administrador inicial
                      </button>
                    )}
                  </div>

                  {!publicRegistrationOpen && (
                    <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
                      {bootstrapRequired
                        ? "El registro público está deshabilitado. Inicializa el administrador mediante bootstrap controlado (CLI o token autorizado)."
                        : "El registro público está cerrado. Si necesitas acceso, solicita a un administrador que cree tu cuenta en la sección Usuarios."}
                    </div>
                  )}

                  {authMode === "bootstrap" && bootstrapRequired && bootstrapTokenConfigured && (
                    <>
                      <div>
                        <label className="mb-1 block text-xs font-medium text-slate-700">
                          Token de bootstrap (X-Bootstrap-Token)
                        </label>
                        <input
                          type="password"
                          required
                          value={bootstrapToken}
                          onChange={(e) => setBootstrapToken(e.target.value)}
                          className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-xs font-medium text-slate-700">
                          Nombre completo
                        </label>
                        <input
                          type="text"
                          required
                          value={fullName}
                          onChange={(e) => setFullName(e.target.value)}
                          className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
                        />
                      </div>
                    </>
                  )}

                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-700">
                      Correo electrónico
                    </label>
                    <input
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-700">
                      Contraseña{" "}
                      {authMode === "bootstrap" && bootstrapRequired
                        ? "(mínimo 10 caracteres)"
                        : ""}
                    </label>
                    <input
                      type="password"
                      required
                      minLength={authMode === "bootstrap" && bootstrapRequired ? 10 : 1}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
                    />
                  </div>

                  {authError && (
                    <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                      {authError}
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={authBusy}
                    className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                  >
                    {authBusy
                      ? "Procesando..."
                      : authMode === "bootstrap" && bootstrapRequired
                        ? "Inicializar administrador"
                        : "Entrar"}
                  </button>
                </form>
              )}
            </section>
          )}
        </main>
      </div>
    </div>
  );
}
export default App;

import { useEffect, useState } from "react";
import { RefreshCw, UserPlus, Users } from "lucide-react";
import { api } from "../../services/api";
import type { User, UserRole } from "../../types/system";

export function UsersAdminView({ user }: { user: User | null }) {
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<UserRole>("auditor");
  const [submitting, setSubmitting] = useState(false);

  async function loadUsers() {
    if (!user || user.role !== "admin") return;
    setLoading(true);
    setError(null);
    try {
      const items = await api.listUsers();
      setUsers(items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo cargar la lista de usuarios.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadUsers();
  }, [user]);

  if (!user || user.role !== "admin") {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Esta sección está restringida exclusivamente a cuentas con rol <strong>administrador</strong>.
      </div>
    );
  }

  async function handleCreateUser(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    setSuccess(null);
    try {
      const created = await api.createUser({
        email: email.trim(),
        full_name: fullName.trim(),
        password,
        role,
      });
      setUsers((prev) => [...prev, created]);
      setFullName("");
      setEmail("");
      setPassword("");
      setRole("auditor");
      setSuccess(`Cuenta creada para ${created.email} con rol ${created.role}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el usuario.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      <section className="rounded-md border border-slate-200 bg-white p-5 lg:col-span-5">
        <div className="flex items-center gap-2 border-b border-slate-200 pb-3">
          <UserPlus className="h-4 w-4 text-slate-700" />
          <h2 className="text-sm font-semibold text-slate-900">Crear nuevo usuario</h2>
        </div>

        <p className="mt-3 text-xs text-slate-500">
          El registro público permanece cerrado. Cada usuario que crees tendrá acceso aislado únicamente
          a sus propios proyectos y auditorías.
        </p>

        <form onSubmit={handleCreateUser} className="mt-4 space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Nombre completo</label>
            <input
              type="text"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Ej. Ana Torres"
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Correo electrónico</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="ana@empresa.com"
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Contraseña temporal (mínimo 10 caracteres)
            </label>
            <input
              type="password"
              required
              minLength={10}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Rol asignado</label>
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as UserRole)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            >
              <option value="auditor">Auditor (gestiona sus propios proyectos y auditorías)</option>
              <option value="viewer">Solo lectura (viewer)</option>
              <option value="admin">Administrador (puede crear usuarios)</option>
            </select>
          </div>

          {error && (
            <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {error}
            </div>
          )}
          {success && (
            <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
              {success}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            <UserPlus className="h-4 w-4" />
            {submitting ? "Creando cuenta..." : "Crear usuario"}
          </button>
        </form>
      </section>

      <section className="overflow-x-auto rounded-md border border-slate-200 bg-white lg:col-span-7">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 text-slate-700" />
            <h2 className="text-sm font-semibold text-slate-900">
              Usuarios registrados ({users.length})
            </h2>
          </div>
          <button
            type="button"
            onClick={() => void loadUsers()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Recargar
          </button>
        </div>

        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 uppercase text-slate-500">
            <tr>
              <th className="px-4 py-2.5">Nombre</th>
              <th className="px-4 py-2.5">Correo</th>
              <th className="px-4 py-2.5">Rol</th>
              <th className="px-4 py-2.5">Estado</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {users.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                  {loading ? "Cargando usuarios..." : "Sin usuarios cargados."}
                </td>
              </tr>
            ) : (
              users.map((u) => (
                <tr key={u.id}>
                  <td className="px-4 py-2.5 font-medium text-slate-800">{u.full_name}</td>
                  <td className="px-4 py-2.5 font-mono text-[11px] text-slate-600">{u.email}</td>
                  <td className="px-4 py-2.5">
                    <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] uppercase text-slate-700">
                      {u.role}
                    </span>
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                        u.is_active
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-slate-200 bg-slate-100 text-slate-600"
                      }`}
                    >
                      {u.is_active ? "Activo" : "Inactivo"}
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}

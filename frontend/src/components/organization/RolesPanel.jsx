import { useState } from "react";
import { AlertCircle, CheckCircle2, Edit3, Plus, Shield } from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

export default function RolesPanel({ roles, permissions, onRefresh }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selectedPermIds, setSelectedPermIds] = useState([]);

  const [editingRole, setEditingRole] = useState(null);
  const [editPermIds, setEditPermIds] = useState([]);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const permIdByCode = Object.fromEntries(permissions.map((p) => [p.code, p.id]));
  const grantablePerms = permissions.filter((p) => p.grantable_by_actor);

  const togglePerm = (id, list, setter) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleCreateRole = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post("/organization/roles", {
        name: name.trim(),
        description: description.trim() || null,
        permission_ids: selectedPermIds,
      });
      setName("");
      setDescription("");
      setSelectedPermIds([]);
      setSuccess("Custom role created.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to create role."));
    } finally {
      setSaving(false);
    }
  };

  const startEditPermissions = (role) => {
    setEditingRole(role);
    const ids = (role.permissions || [])
      .map((code) => permIdByCode[code])
      .filter(Boolean);
    setEditPermIds(ids);
    setError("");
    setSuccess("");
  };

  const handleSavePermissions = async (e) => {
    e.preventDefault();
    if (!editingRole) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.put(`/organization/roles/${editingRole.id}/permissions`, {
        permission_ids: editPermIds,
      });
      setEditingRole(null);
      setSuccess("Role permissions updated.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to update role permissions."));
    } finally {
      setSaving(false);
    }
  };

  const handleDeactivateRole = async (roleId) => {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post(`/organization/roles/${roleId}/deactivate`);
      setSuccess("Role deactivated.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to deactivate role."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {success && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 flex items-center gap-2 text-xs text-emerald-700">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{success}</span>
        </div>
      )}

      <form
        onSubmit={handleCreateRole}
        className="bg-slate-50 rounded-xl border border-slate-200 p-4 space-y-3"
      >
        <h3 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
          <Plus className="w-4 h-4 text-brand-aqua" />
          Create Custom Role
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <input
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Role name (e.g. Department Approver)"
            className="px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
          />
          <input
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Optional description"
            className="px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
          />
        </div>
        <div>
          <p className="text-xs font-medium text-slate-700 mb-2">
            Permissions ({grantablePerms.length} grantable)
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 max-h-44 overflow-y-auto p-2.5 bg-white border border-slate-200 rounded-lg">
            {grantablePerms.map((p) => (
              <label
                key={p.id}
                className="flex items-start gap-2 text-xs text-slate-700 cursor-pointer"
              >
                <input
                  type="checkbox"
                  checked={selectedPermIds.includes(p.id)}
                  onChange={() =>
                    togglePerm(p.id, selectedPermIds, setSelectedPermIds)
                  }
                  className="mt-0.5"
                />
                <span>
                  <span className="font-mono text-[11px] font-medium">{p.code}</span>
                </span>
              </label>
            ))}
          </div>
        </div>
        <button
          type="submit"
          disabled={saving}
          className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium disabled:opacity-50"
        >
          Create Role
        </button>
      </form>

      <div className="border border-slate-200 rounded-xl divide-y divide-slate-100 bg-white">
        {roles.length === 0 ? (
          <p className="p-4 text-xs text-slate-500">No roles available.</p>
        ) : (
          roles.map((r) => (
            <div key={r.id} className="p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2 min-w-0">
                  <Shield className="w-4 h-4 text-brand-aqua shrink-0" />
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-slate-900 break-words">
                      {r.name}{" "}
                      {r.is_system && (
                        <span className="ml-1 px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">
                          System
                        </span>
                      )}
                    </p>
                    {r.description && (
                      <p className="text-xs text-slate-500">{r.description}</p>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs font-medium ${
                      r.is_active
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {r.is_active ? "Active" : "Inactive"}
                  </span>
                  {!r.is_system && (
                    <>
                      <button
                        type="button"
                        onClick={() => startEditPermissions(r)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-300 hover:bg-slate-50 text-xs text-slate-700"
                      >
                        <Edit3 className="w-3 h-3" />
                        Permissions
                      </button>
                      {r.is_active && (
                        <button
                          type="button"
                          disabled={saving}
                          onClick={() => handleDeactivateRole(r.id)}
                          className="px-2.5 py-1 rounded-lg border border-rose-200 hover:bg-rose-50 text-xs text-rose-700"
                        >
                          Deactivate
                        </button>
                      )}
                    </>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {(r.permissions || []).map((code) => (
                  <span
                    key={code}
                    className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 font-mono text-[11px] break-all"
                  >
                    {code}
                  </span>
                ))}
              </div>

              {editingRole?.id === r.id && (
                <form
                  onSubmit={handleSavePermissions}
                  className="mt-3 p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-3"
                >
                  <p className="text-xs font-semibold text-slate-800">
                    Update Permissions for {r.name}
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 max-h-40 overflow-y-auto p-2 bg-white border border-slate-200 rounded-lg">
                    {grantablePerms.map((p) => (
                      <label
                        key={p.id}
                        className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={editPermIds.includes(p.id)}
                          onChange={() =>
                            togglePerm(p.id, editPermIds, setEditPermIds)
                          }
                        />
                        <span className="font-mono text-[11px]">{p.code}</span>
                      </label>
                    ))}
                  </div>
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setEditingRole(null)}
                      className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={saving}
                      className="px-3 py-1.5 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium"
                    >
                      Save Permissions
                    </button>
                  </div>
                </form>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}

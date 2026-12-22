import { useState } from "react";
import {
  AlertCircle,
  Building2,
  CheckCircle2,
  Edit3,
  Plus,
  UserMinus,
  UserPlus,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

export default function DepartmentsPanel({
  departments,
  memberships,
  onRefresh,
}) {
  const [name, setName] = useState("");
  const [parentId, setParentId] = useState("");
  const [editing, setEditing] = useState(null);

  const [assignDeptId, setAssignDeptId] = useState("");
  const [assignMemberId, setAssignMemberId] = useState("");

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const activeDepts = departments.filter((d) => d.is_active);
  const activeMembers = memberships.filter((m) => m.status === "active");
  const deptNameById = Object.fromEntries(departments.map((d) => [d.id, d.name]));

  const handleCreate = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post("/organization/departments", {
        name: name.trim(),
        parent_department_id: parentId || null,
      });
      setName("");
      setParentId("");
      setSuccess("Department created.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to create department."));
    } finally {
      setSaving(false);
    }
  };

  const handleUpdate = async (e) => {
    e.preventDefault();
    if (!editing) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(`/organization/departments/${editing.id}`, {
        name: editing.name.trim(),
        parent_department_id: editing.parent_department_id || null,
      });
      setEditing(null);
      setSuccess("Department updated.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to update department."));
    } finally {
      setSaving(false);
    }
  };

  const handleDeactivate = async (deptId) => {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post(`/organization/departments/${deptId}/deactivate`);
      setSuccess("Department deactivated.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to deactivate department."));
    } finally {
      setSaving(false);
    }
  };

  const handleAssignMember = async (action) => {
    const targetDeptId = assignDeptId || activeDepts[0]?.id || "";
    const targetMemberId = assignMemberId || activeMembers[0]?.id || "";
    if (!targetDeptId || !targetMemberId) {
      setError("Select an active department and an active membership.");
      return;
    }
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      if (action === "assign") {
        await apiClient.post(
          `/organization/departments/${targetDeptId}/members/${targetMemberId}`
        );
        setSuccess("Employee assigned to department.");
      } else {
        await apiClient.delete(
          `/organization/departments/${targetDeptId}/members/${targetMemberId}`
        );
        setSuccess("Employee removed from department.");
      }
    } catch (err) {
      setError(extractApiError(err, `Failed to ${action} employee department.`));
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
        onSubmit={handleCreate}
        className="bg-slate-50 rounded-xl border border-slate-200 p-4 space-y-3"
      >
        <h3 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
          <Plus className="w-4 h-4 text-brand-aqua" />
          Create Department
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <input
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Department name (e.g. Engineering)"
            className="px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
          />
          <select
            value={parentId}
            onChange={(e) => setParentId(e.target.value)}
            className="px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
          >
            <option value="">No parent department</option>
            {activeDepts.map((d) => (
              <option key={d.id} value={d.id}>
                Parent: {d.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            disabled={saving}
            className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium disabled:opacity-50"
          >
            Create Department
          </button>
        </div>
      </form>

      <div className="bg-slate-50 rounded-xl border border-slate-200 p-4 space-y-3">
        <h3 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
          <UserPlus className="w-4 h-4 text-brand-aqua" />
          Assign Employee to Department
        </h3>
        {activeDepts.length === 0 || activeMembers.length === 0 ? (
          <p className="text-xs text-slate-500">
            Requires at least one active department and one active organization membership.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <select
              value={assignDeptId || activeDepts[0]?.id || ""}
              onChange={(e) => setAssignDeptId(e.target.value)}
              className="w-full min-w-0 px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
            >
              {activeDepts.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
            <select
              value={assignMemberId || activeMembers[0]?.id || ""}
              onChange={(e) => setAssignMemberId(e.target.value)}
              className="w-full min-w-0 px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white md:col-span-2"
            >
              {activeMembers.map((m) => (
                <option key={m.id} value={m.id}>
                  Membership {m.id} (User {m.user_id})
                </option>
              ))}
            </select>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => handleAssignMember("assign")}
                className="flex-1 px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-medium disabled:opacity-50"
              >
                Assign
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleAssignMember("unassign")}
                className="px-3 py-2 rounded-lg border border-rose-300 bg-white hover:bg-rose-50 text-rose-700 text-xs font-medium disabled:opacity-50"
                title="Remove from department"
                aria-label="Remove from department"
              >
                <UserMinus className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="border border-slate-200 rounded-xl divide-y divide-slate-100 bg-white">
        {departments.length === 0 ? (
          <p className="p-4 text-xs text-slate-500">No departments created yet.</p>
        ) : (
          departments.map((d) =>
            editing?.id === d.id ? (
              <form key={d.id} onSubmit={handleUpdate} className="p-4 space-y-3 bg-slate-50">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <input
                    type="text"
                    required
                    value={editing.name}
                    onChange={(e) =>
                      setEditing((prev) => ({ ...prev, name: e.target.value }))
                    }
                    className="px-3 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                  />
                  <select
                    value={editing.parent_department_id || ""}
                    onChange={(e) =>
                      setEditing((prev) => ({
                        ...prev,
                        parent_department_id: e.target.value,
                      }))
                    }
                    className="px-3 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                  >
                    <option value="">No parent department</option>
                    {activeDepts
                      .filter((other) => other.id !== d.id)
                      .map((other) => (
                        <option key={other.id} value={other.id}>
                          Parent: {other.name}
                        </option>
                      ))}
                  </select>
                </div>
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setEditing(null)}
                    className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={saving}
                    className="px-3 py-1.5 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium"
                  >
                    Save
                  </button>
                </div>
              </form>
            ) : (
              <div key={d.id} className="p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Building2 className="w-4 h-4 text-brand-aqua shrink-0" />
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-slate-900 truncate">{d.name}</p>
                    <p className="text-xs text-slate-500 truncate">
                      {d.parent_department_id
                        ? `Parent: ${deptNameById[d.parent_department_id] || d.parent_department_id}`
                        : "Top-level department"}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs font-medium ${
                      d.is_active
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {d.is_active ? "Active" : "Inactive"}
                  </span>
                  <button
                    type="button"
                    onClick={() => setEditing({ ...d })}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-300 hover:bg-slate-50 text-xs text-slate-700"
                  >
                    <Edit3 className="w-3 h-3" />
                    Edit
                  </button>
                  {d.is_active && (
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => handleDeactivate(d.id)}
                      className="px-2.5 py-1 rounded-lg border border-rose-200 hover:bg-rose-50 text-xs text-rose-700"
                    >
                      Deactivate
                    </button>
                  )}
                </div>
              </div>
            )
          )
        )}
      </div>
    </div>
  );
}

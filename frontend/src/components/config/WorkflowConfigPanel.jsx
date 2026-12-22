import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  GitBranch,
  Plus,
  Rocket,
  Save,
  Trash2,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

const APPROVER_PERMISSIONS = [
  { value: "approvals.approve.department", label: "Department Approver (approvals.approve.department)" },
  { value: "approvals.approve.finance", label: "Finance Approver (approvals.approve.finance)" },
];

const APPROVER_SCOPES = {
  REQUEST_DEPARTMENT: "Request Department (REQUEST_DEPARTMENT)",
  ORGANIZATION: "Organization-wide (ORGANIZATION)",
};

function scopeForPermission(permissionCode) {
  return permissionCode === "approvals.approve.department"
    ? "REQUEST_DEPARTMENT"
    : "ORGANIZATION";
}

export default function WorkflowConfigPanel({ requestTypes }) {
  const [definitions, setDefinitions] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [selectedDefId, setSelectedDefId] = useState("");
  const [defDetail, setDefDetail] = useState(null);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [steps, setSteps] = useState([]);

  const [newRequestTypeId, setNewRequestTypeId] = useState("");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");

  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const loadDefinitions = useCallback(async (preferDefId = "") => {
    setLoading(true);
    setError("");
    try {
      const [wfRes, deptRes] = await Promise.all([
        apiClient.get("/organization/workflows?include_inactive=true"),
        apiClient.get("/organization/departments").catch(() => ({ data: [] })),
      ]);
      const list = Array.isArray(wfRes.data) ? wfRes.data : [];
      setDefinitions(list);
      setDepartments(Array.isArray(deptRes.data) ? deptRes.data : []);
      setSelectedDefId((prev) => {
        const candidate = preferDefId || prev;
        if (candidate && list.some((d) => d.id === candidate)) return candidate;
        return list[0]?.id || "";
      });
    } catch (err) {
      setError(extractApiError(err, "Failed to load workflows."));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDefinitionDetail = useCallback(async (defId, preferVersionId = "") => {
    if (!defId) {
      setDefDetail(null);
      setSelectedVersionId("");
      setSteps([]);
      return;
    }
    try {
      const res = await apiClient.get(`/organization/workflows/${defId}`);
      const detail = res.data;
      setDefDetail(detail);
      const versions = Array.isArray(detail?.versions) ? detail.versions : [];
      const target =
        versions.find((v) => v.id === preferVersionId) ||
        versions.find((v) => v.status === "DRAFT") ||
        versions[0] ||
        null;
      setSelectedVersionId(target?.id || "");
      setSteps(
        Array.isArray(target?.steps)
          ? target.steps.map((s) => ({
              sequence_number: s.sequence_number,
              label: s.label,
              approver_permission_code: s.approver_permission_code,
              approver_scope: s.approver_scope,
              department_id: s.department_id || "",
              rejection_behavior: s.rejection_behavior || "REJECT_REQUEST",
            }))
          : []
      );
    } catch (err) {
      setError(extractApiError(err, "Failed to load workflow details."));
    }
  }, []);

  useEffect(() => {
    loadDefinitions();
  }, [loadDefinitions]);

  useEffect(() => {
    if (requestTypes.length > 0 && !newRequestTypeId) {
      setNewRequestTypeId(requestTypes[0].id);
    }
  }, [requestTypes, newRequestTypeId]);

  useEffect(() => {
    loadDefinitionDetail(selectedDefId);
  }, [selectedDefId, loadDefinitionDetail]);

  useEffect(() => {
    if (!confirmPublish || saving) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setConfirmPublish(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmPublish, saving]);

  const handleCreateDefinition = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      const res = await apiClient.post("/organization/workflows", {
        request_type_id: newRequestTypeId,
        code: newCode.trim().toLowerCase(),
        name: newName.trim(),
      });
      setNewCode("");
      setNewName("");
      setSuccess(`Workflow "${res.data.name}" created.`);
      await loadDefinitions(res.data.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to create workflow definition."));
    } finally {
      setSaving(false);
    }
  };

  const handleToggleActive = async (def) => {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(`/organization/workflows/${def.id}`, {
        is_active: !def.is_active,
      });
      await loadDefinitions(def.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to update workflow status."));
    } finally {
      setSaving(false);
    }
  };

  const handleCreateVersion = async () => {
    if (!selectedDefId) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      const res = await apiClient.post(`/organization/workflows/${selectedDefId}/versions`);
      setSuccess(`Draft workflow version v${res.data.version_number} created.`);
      await loadDefinitionDetail(selectedDefId, res.data.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to create workflow version."));
    } finally {
      setSaving(false);
    }
  };

  const versions = Array.isArray(defDetail?.versions) ? defDetail.versions : [];
  const selectedVersion = versions.find((v) => v.id === selectedVersionId) || null;
  const isDraft = selectedVersion?.status === "DRAFT";

  const selectVersion = (v) => {
    setSelectedVersionId(v.id);
    setSteps(
      Array.isArray(v.steps)
        ? v.steps.map((s) => ({
            sequence_number: s.sequence_number,
            label: s.label,
            approver_permission_code: s.approver_permission_code,
            approver_scope: s.approver_scope,
            department_id: s.department_id || "",
            rejection_behavior: s.rejection_behavior || "REJECT_REQUEST",
          }))
        : []
    );
    setError("");
    setSuccess("");
  };

  const addStep = () => {
    setSteps((prev) => [
      ...prev,
      {
        sequence_number: prev.length + 1,
        label: `Step ${prev.length + 1}`,
        approver_permission_code: "approvals.approve.department",
        approver_scope: "REQUEST_DEPARTMENT",
        department_id: "",
        rejection_behavior: "REJECT_REQUEST",
      },
    ]);
  };

  const updateStep = (idx, patch) => {
    setSteps((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)));
  };

  const removeStep = (idx) => {
    setSteps((prev) =>
      prev
        .filter((_, i) => i !== idx)
        .map((s, i) => ({ ...s, sequence_number: i + 1 }))
    );
  };

  const buildValidatedStepsPayload = () => {
    if (steps.length === 0) {
      return { error: "At least one approval step is required." };
    }
    const normalized = [];
    for (let i = 0; i < steps.length; i += 1) {
      const s = steps[i];
      const label = (s.label || "").trim();
      if (!label) {
        return { error: `Step #${i + 1}: Label must not be blank.` };
      }
      const resolvedScope = scopeForPermission(s.approver_permission_code);
      normalized.push({
        sequence_number: i + 1,
        label,
        approver_permission_code: s.approver_permission_code,
        approver_scope: resolvedScope,
        department_id:
          resolvedScope === "REQUEST_DEPARTMENT" && s.department_id
            ? s.department_id
            : null,
        rejection_behavior: "REJECT_REQUEST",
      });
    }
    return { steps: normalized };
  };

  const handleSaveSteps = async () => {
    if (!selectedVersion || !isDraft) return;
    const built = buildValidatedStepsPayload();
    if (built.error) {
      setError(built.error);
      return;
    }
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.put(`/organization/workflow-versions/${selectedVersion.id}/steps`, {
        steps: built.steps,
      });
      setSuccess(`Saved ${built.steps.length} step(s) on v${selectedVersion.version_number}.`);
      await loadDefinitionDetail(selectedDefId, selectedVersion.id);
    } catch (err) {
      setError(extractApiError(err, "Failed to save workflow steps."));
    } finally {
      setSaving(false);
    }
  };

  const handlePublishVersion = async () => {
    if (!selectedVersion || !isDraft) return;
    const built = buildValidatedStepsPayload();
    if (built.error) {
      setConfirmPublish(false);
      setError(built.error);
      return;
    }
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.put(`/organization/workflow-versions/${selectedVersion.id}/steps`, {
        steps: built.steps,
      });
      await apiClient.post(
        `/organization/workflow-versions/${selectedVersion.id}/publish`,
        {}
      );
      setConfirmPublish(false);
      setSuccess(`Workflow version v${selectedVersion.version_number} published.`);
      await loadDefinitionDetail(selectedDefId, selectedVersion.id);
    } catch (err) {
      setConfirmPublish(false);
      setError(extractApiError(err, "Failed to publish workflow version."));
    } finally {
      setSaving(false);
    }
  };

  const typeNameById = Object.fromEntries(requestTypes.map((rt) => [rt.id, rt.name]));

  return (
    <div className="space-y-6">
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
        onSubmit={handleCreateDefinition}
        className="bg-white rounded-xl border border-slate-200 p-5 space-y-4"
      >
        <h2 className="text-base font-semibold text-slate-900 flex items-center gap-2">
          <Plus className="w-4 h-4 text-brand-aqua" />
          Create Workflow Definition
        </h2>
        {requestTypes.length === 0 ? (
          <p className="text-xs text-amber-700">
            Create at least one Request Type before creating a workflow definition.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <select
              value={newRequestTypeId}
              onChange={(e) => setNewRequestTypeId(e.target.value)}
              className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
            >
              {requestTypes.map((rt) => (
                <option key={rt.id} value={rt.id}>
                  {rt.name} ({rt.code})
                </option>
              ))}
            </select>
            <input
              type="text"
              required
              value={newCode}
              onChange={(e) => setNewCode(e.target.value)}
              placeholder="leave-approval"
              className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
            />
            <input
              type="text"
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Leave Approval Workflow"
              className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
            />
            <button
              type="submit"
              disabled={saving}
              className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-sm font-medium disabled:opacity-50"
            >
              Create Workflow
            </button>
          </div>
        )}
      </form>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 bg-slate-50">
            <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wide">
              Workflow Definitions ({definitions.length})
            </h3>
          </div>
          {loading ? (
            <p className="p-4 text-sm text-slate-500">Loading workflows...</p>
          ) : definitions.length === 0 ? (
            <p className="p-4 text-sm text-slate-500">No workflow definitions yet.</p>
          ) : (
            <div className="divide-y divide-slate-100">
              {definitions.map((wf) => (
                <div
                  key={wf.id}
                  onClick={() => setSelectedDefId(wf.id)}
                  className={`p-4 cursor-pointer flex items-center justify-between gap-2 ${
                    wf.id === selectedDefId ? "bg-brand-aqua-soft/70" : "hover:bg-surface-canvas"
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <GitBranch className="w-3.5 h-3.5 text-brand-aqua shrink-0" />
                      <p className="text-sm font-semibold text-slate-900 truncate">
                        {wf.name}
                      </p>
                    </div>
                    <p className="text-xs text-slate-500 truncate">
                      {wf.code} · {typeNameById[wf.request_type_id] || "Request Type"}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleToggleActive(wf);
                    }}
                    className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                      wf.is_active
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {wf.is_active ? "Active" : "Inactive"}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-5 space-y-4">
          {!defDetail ? (
            <p className="text-sm text-slate-500">
              Select a workflow definition to configure its versions and approval steps.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900">
                    {defDetail.name}
                  </h3>
                  <p className="text-xs text-slate-500">Code: {defDetail.code}</p>
                </div>
                <button
                  type="button"
                  onClick={handleCreateVersion}
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-xs font-medium text-white disabled:opacity-50"
                >
                  <Plus className="w-3.5 h-3.5" />
                  New Workflow Version
                </button>
              </div>

              {versions.length === 0 ? (
                <p className="text-sm text-slate-500">
                  No versions yet. Create a version to configure approval steps.
                </p>
              ) : (
                <>
                  <div className="flex flex-wrap gap-2">
                    {versions.map((v) => (
                      <button
                        key={v.id}
                        type="button"
                        onClick={() => selectVersion(v)}
                        className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium border ${
                          v.id === selectedVersionId
                            ? "bg-brand-aqua-soft border-brand-aqua text-brand-ocean"
                            : "bg-white border-surface-line text-ink hover:bg-surface-canvas"
                        }`}
                      >
                        <span>v{v.version_number}</span>
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                            v.status === "PUBLISHED"
                              ? "bg-emerald-100 text-emerald-700"
                              : "bg-amber-100 text-amber-700"
                          }`}
                        >
                          {v.status}
                        </span>
                      </button>
                    ))}
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs text-slate-500">
                      {isDraft
                        ? "Configure sequential approval steps. Only REJECT_REQUEST rejection behavior is supported."
                        : "Published workflow versions are immutable."}
                    </p>
                    {isDraft && (
                      <button
                        type="button"
                        onClick={addStep}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        Add Step
                      </button>
                    )}
                  </div>

                  {steps.length === 0 ? (
                    <div className="p-5 rounded-lg border border-dashed border-slate-300 text-center text-xs text-slate-500">
                      No approval steps configured yet.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {steps.map((step, idx) => (
                        <div
                          key={idx}
                          className="p-4 rounded-xl border border-slate-200 bg-slate-50 space-y-3"
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-semibold text-slate-700">
                              Step {idx + 1}
                            </span>
                            {isDraft && (
                              <button
                                type="button"
                                onClick={() => removeStep(idx)}
                                className="p-1.5 rounded text-rose-600 hover:bg-rose-50 hover:text-rose-700"
                                title="Remove step"
                                aria-label="Remove step"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            <div>
                              <label className="block text-[11px] font-medium text-slate-600 mb-1">
                                Step Label
                              </label>
                              <input
                                type="text"
                                disabled={!isDraft}
                                value={step.label}
                                onChange={(e) =>
                                  updateStep(idx, { label: e.target.value })
                                }
                                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                              />
                            </div>
                            <div>
                              <label className="block text-[11px] font-medium text-slate-600 mb-1">
                                Approver Permission
                              </label>
                              <select
                                disabled={!isDraft}
                                value={step.approver_permission_code}
                                onChange={(e) => {
                                  const nextPermission = e.target.value;
                                  const nextScope = scopeForPermission(nextPermission);
                                  updateStep(idx, {
                                    approver_permission_code: nextPermission,
                                    approver_scope: nextScope,
                                    department_id:
                                      nextScope === "ORGANIZATION"
                                        ? ""
                                        : step.department_id,
                                  });
                                }}
                                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                              >
                                {APPROVER_PERMISSIONS.map((p) => (
                                  <option key={p.value} value={p.value}>
                                    {p.label}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <label className="block text-[11px] font-medium text-slate-600 mb-1">
                                Approver Scope (auto-paired)
                              </label>
                              <input
                                type="text"
                                readOnly
                                disabled
                                value={
                                  APPROVER_SCOPES[
                                    scopeForPermission(step.approver_permission_code)
                                  ]
                                }
                                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-slate-100 text-slate-700"
                              />
                            </div>
                            <div>
                              <label className="block text-[11px] font-medium text-slate-600 mb-1">
                                Rejection Behavior
                              </label>
                              <select
                                disabled
                                value="REJECT_REQUEST"
                                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-slate-100 text-slate-700"
                              >
                                <option value="REJECT_REQUEST">REJECT_REQUEST</option>
                              </select>
                            </div>
                          </div>

                          {step.approver_scope === "REQUEST_DEPARTMENT" && (
                            <div>
                              <label className="block text-[11px] font-medium text-slate-600 mb-1">
                                Specific Department (optional; defaults to requester&apos;s department)
                              </label>
                              <select
                                disabled={!isDraft}
                                value={step.department_id || ""}
                                onChange={(e) =>
                                  updateStep(idx, { department_id: e.target.value })
                                }
                                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white disabled:bg-slate-100"
                              >
                                <option value="">Requester&apos;s department</option>
                                {departments.map((d) => (
                                  <option key={d.id} value={d.id}>
                                    {d.name}
                                  </option>
                                ))}
                              </select>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {isDraft && (
                    <div className="flex flex-wrap justify-end gap-2 pt-2 border-t border-slate-200">
                      <button
                        type="button"
                        onClick={handleSaveSteps}
                        disabled={saving}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
                      >
                        <Save className="w-3.5 h-3.5" />
                        Save Steps
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmPublish(true)}
                        disabled={saving}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white disabled:opacity-50"
                      >
                        <Rocket className="w-3.5 h-3.5" />
                        Publish Workflow
                      </button>
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </div>
      </div>

      {confirmPublish && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="workflow-publish-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl p-5 sm:p-6 space-y-4">
            <h3
              id="workflow-publish-confirm-title"
              className="text-base font-semibold text-slate-900"
            >
              Confirm Workflow Version Publish
            </h3>
            <p className="text-sm text-slate-600">
              Publish <strong>{defDetail?.name}</strong> v{selectedVersion?.version_number}?
              New requests for this request type will use this workflow version.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => setConfirmPublish(false)}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={handlePublishVersion}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white disabled:opacity-50"
              >
                {saving ? "Publishing..." : "Confirm Publish"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Edit3,
  FileText,
  GitBranch,
  Layers,
  Plus,
  RefreshCw,
} from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import FormBuilderPanel from "../components/config/FormBuilderPanel";
import WorkflowConfigPanel from "../components/config/WorkflowConfigPanel";
import { useAuth } from "../context/AuthContext";

export default function RequestConfigurationPage() {
  const { activeOrgId, orgConfigPermissions } = useAuth();
  const canManageTypes = Boolean(orgConfigPermissions?.manageRequestTypes);
  const canManageTemplates = Boolean(orgConfigPermissions?.manageRequestTemplates);

  const availableTabs = useMemo(() => {
    const tabs = [];
    if (canManageTypes) tabs.push({ key: "types", label: "Request Types", icon: Layers });
    if (canManageTemplates)
      tabs.push({
        key: "templates",
        label: "Templates & Form Builder",
        icon: FileText,
      });
    if (canManageTypes) tabs.push({ key: "workflows", label: "Workflows", icon: GitBranch });
    return tabs;
  }, [canManageTypes, canManageTemplates]);

  const [activeTab, setActiveTab] = useState("");
  const [requestTypes, setRequestTypes] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");

  const [rtCode, setRtCode] = useState("");
  const [rtName, setRtName] = useState("");
  const [rtDesc, setRtDesc] = useState("");
  const [rtApprovalRequired, setRtApprovalRequired] = useState(false);
  const [editingType, setEditingType] = useState(null);

  const [tplTypeId, setTplTypeId] = useState("");
  const [tplSlug, setTplSlug] = useState("");
  const [tplName, setTplName] = useState("");
  const [tplDesc, setTplDesc] = useState("");
  const [editingTemplate, setEditingTemplate] = useState(null);

  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  useEffect(() => {
    if (availableTabs.length === 0) {
      setActiveTab("");
    } else if (!availableTabs.some((t) => t.key === activeTab)) {
      setActiveTab(availableTabs[0].key);
    }
  }, [availableTabs, activeTab]);

  const loadData = useCallback(async () => {
    if (!activeOrgId || (!canManageTypes && !canManageTemplates)) return;
    setLoading(true);
    setError("");
    try {
      const typesPromise = canManageTypes
        ? apiClient.get("/organization/request-types?include_inactive=true")
        : apiClient.get("/organization/request-catalog/types");
      const templatesPromise = canManageTemplates
        ? apiClient.get("/organization/request-templates?include_inactive=true")
        : Promise.resolve({ data: [] });

      const [rtRes, tplRes] = await Promise.all([typesPromise, templatesPromise]);
      const typesList = Array.isArray(rtRes.data) ? rtRes.data : [];
      const tplList = Array.isArray(tplRes.data) ? tplRes.data : [];

      setRequestTypes(typesList);
      setTemplates(tplList);

      setTplTypeId((prev) => {
        if (prev && typesList.some((t) => t.id === prev)) return prev;
        return typesList[0]?.id || "";
      });
      setSelectedTemplateId((prev) => {
        if (prev && tplList.some((t) => t.id === prev)) return prev;
        return tplList[0]?.id || "";
      });
    } catch (err) {
      setError(extractApiError(err, "Failed to load request configuration."));
    } finally {
      setLoading(false);
    }
  }, [activeOrgId, canManageTypes, canManageTemplates]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleCreateType = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post("/organization/request-types", {
        code: rtCode.trim().toLowerCase(),
        name: rtName.trim(),
        description: rtDesc.trim() || null,
        approval_required: Boolean(rtApprovalRequired),
      });
      setRtCode("");
      setRtName("");
      setRtDesc("");
      setRtApprovalRequired(false);
      setSuccess("Request type created.");
      await loadData();
    } catch (err) {
      setError(extractApiError(err, "Failed to create request type."));
    } finally {
      setSaving(false);
    }
  };

  const handleUpdateType = async (e) => {
    e.preventDefault();
    if (!editingType) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(`/organization/request-types/${editingType.id}`, {
        code: editingType.code.trim().toLowerCase(),
        name: editingType.name.trim(),
        description: editingType.description?.trim() || null,
        is_active: Boolean(editingType.is_active),
        approval_required: Boolean(editingType.approval_required),
      });
      setEditingType(null);
      setSuccess("Request type updated.");
      await loadData();
    } catch (err) {
      setError(extractApiError(err, "Failed to update request type."));
    } finally {
      setSaving(false);
    }
  };

  const handleCreateTemplate = async (e) => {
    e.preventDefault();
    if (!tplTypeId) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      const res = await apiClient.post(
        `/organization/request-types/${tplTypeId}/templates`,
        {
          request_type_id: tplTypeId,
          slug: tplSlug.trim().toLowerCase(),
          name: tplName.trim(),
          description: tplDesc.trim() || null,
        }
      );
      setTplSlug("");
      setTplName("");
      setTplDesc("");
      setSelectedTemplateId(res.data.id);
      setSuccess(`Template "${res.data.name}" created.`);
      await loadData();
    } catch (err) {
      setError(extractApiError(err, "Failed to create template."));
    } finally {
      setSaving(false);
    }
  };

  const handleUpdateTemplate = async (e) => {
    e.preventDefault();
    if (!editingTemplate) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(`/organization/request-templates/${editingTemplate.id}`, {
        request_type_id: editingTemplate.request_type_id,
        slug: editingTemplate.slug.trim().toLowerCase(),
        name: editingTemplate.name.trim(),
        description: editingTemplate.description?.trim() || null,
        is_active: Boolean(editingTemplate.is_active),
      });
      setEditingTemplate(null);
      setSuccess("Template updated.");
      await loadData();
    } catch (err) {
      setError(extractApiError(err, "Failed to update template."));
    } finally {
      setSaving(false);
    }
  };

  if (!canManageTypes && !canManageTemplates) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-2">
        <AlertCircle className="w-8 h-8 text-amber-500 mx-auto" />
        <h1 className="text-lg font-semibold text-slate-900">
          Insufficient Permissions
        </h1>
        <p className="text-sm text-slate-500">
          Request configuration requires <code>request_types.manage</code> or{" "}
          <code>request_templates.manage</code> in an active organization.
        </p>
      </div>
    );
  }

  const selectedTemplate = templates.find((t) => t.id === selectedTemplateId) || null;
  const typeNameById = Object.fromEntries(requestTypes.map((rt) => [rt.id, rt.name]));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">Request Configuration</h1>
          <p className="text-sm text-slate-500 mt-1">
            Configure request types, form templates, published versions, and approval workflows.
          </p>
        </div>
        <button
          type="button"
          onClick={loadData}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-3">
        {availableTabs.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            onClick={() => {
              setActiveTab(key);
              setError("");
              setSuccess("");
            }}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-medium border transition-colors ${
              activeTab === key
                ? "bg-brand-aqua text-white border-brand-aqua shadow-sm"
                : "bg-white text-ink border-surface-line hover:bg-brand-aqua-tint hover:border-brand-aqua-border"
            }`}
          >
            <Icon className="w-3.5 h-3.5" />
            {label}
          </button>
        ))}
      </div>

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

      {activeTab === "types" && canManageTypes && (
        <div className="space-y-6">
          <form
            onSubmit={handleCreateType}
            className="bg-white rounded-xl border border-slate-200 p-5 space-y-4"
          >
            <h2 className="text-base font-semibold text-slate-900 flex items-center gap-2">
              <Plus className="w-4 h-4 text-brand-aqua" />
              Create Request Type
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <input
                type="text"
                required
                value={rtCode}
                onChange={(e) => setRtCode(e.target.value)}
                placeholder="leave"
                className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
              <input
                type="text"
                required
                value={rtName}
                onChange={(e) => setRtName(e.target.value)}
                placeholder="Leave Request"
                className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
              <input
                type="text"
                value={rtDesc}
                onChange={(e) => setRtDesc(e.target.value)}
                placeholder="Optional description"
                className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={Boolean(rtApprovalRequired)}
                onChange={(e) => setRtApprovalRequired(e.target.checked)}
              />
              Approval Required
            </label>
            <div>
              <button
                type="submit"
                disabled={saving}
                className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-sm font-medium disabled:opacity-50"
              >
                Create Request Type
              </button>
            </div>
          </form>

          <div className="bg-white rounded-xl border border-slate-200 divide-y divide-slate-100">
            {requestTypes.length === 0 ? (
              <p className="p-5 text-sm text-slate-500">No request types created yet.</p>
            ) : (
              requestTypes.map((rt) =>
                editingType?.id === rt.id ? (
                  <form key={rt.id} onSubmit={handleUpdateType} className="p-4 space-y-3 bg-slate-50">
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                      <input
                        type="text"
                        required
                        value={editingType.code}
                        onChange={(e) =>
                          setEditingType((prev) => ({ ...prev, code: e.target.value }))
                        }
                        className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm bg-white"
                      />
                      <input
                        type="text"
                        required
                        value={editingType.name}
                        onChange={(e) =>
                          setEditingType((prev) => ({ ...prev, name: e.target.value }))
                        }
                        className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm bg-white"
                      />
                      <input
                        type="text"
                        value={editingType.description || ""}
                        onChange={(e) =>
                          setEditingType((prev) => ({ ...prev, description: e.target.value }))
                        }
                        placeholder="Description"
                        className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm bg-white"
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-4">
                        <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                          <input
                            type="checkbox"
                            checked={Boolean(editingType.is_active)}
                            onChange={(e) =>
                              setEditingType((prev) => ({ ...prev, is_active: e.target.checked }))
                            }
                          />
                          Active
                        </label>
                        <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                          <input
                            type="checkbox"
                            checked={Boolean(editingType.approval_required)}
                            onChange={(e) =>
                              setEditingType((prev) => ({
                                ...prev,
                                approval_required: e.target.checked,
                              }))
                            }
                          />
                          Approval Required
                        </label>
                      </div>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => setEditingType(null)}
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
                    </div>
                  </form>
                ) : (
                  <div key={rt.id} className="p-4 flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-slate-900 break-words">
                        {rt.name} <span className="text-xs font-normal text-slate-500">({rt.code})</span>
                      </p>
                      {rt.description && (
                        <p className="text-xs text-slate-500 mt-0.5 break-words">{rt.description}</p>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`px-2 py-0.5 rounded-full text-xs font-medium ${
                          rt.approval_required
                            ? "bg-brand-aqua-soft text-brand-ocean"
                            : "bg-surface-subtle text-ink-muted"
                        }`}
                      >
                        {rt.approval_required ? "Approval Required" : "No Approval"}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-xs font-medium ${
                          rt.is_active
                            ? "bg-emerald-100 text-emerald-700"
                            : "bg-slate-200 text-slate-600"
                        }`}
                      >
                        {rt.is_active ? "Active" : "Inactive"}
                      </span>
                      <button
                        type="button"
                        onClick={() => setEditingType({ ...rt })}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-300 hover:bg-slate-50 text-xs text-slate-700"
                      >
                        <Edit3 className="w-3 h-3" />
                        Edit
                      </button>
                    </div>
                  </div>
                )
              )
            )}
          </div>
        </div>
      )}

      {activeTab === "templates" && canManageTemplates && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="space-y-4">
            <form
              onSubmit={handleCreateTemplate}
              className="bg-white rounded-xl border border-slate-200 p-4 space-y-3"
            >
              <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-2">
                <Plus className="w-4 h-4 text-brand-aqua" />
                Create Request Template
              </h2>
              {requestTypes.length === 0 ? (
                <p className="text-xs text-amber-700">
                  Create a Request Type first before adding templates.
                </p>
              ) : (
                <>
                  <select
                    value={tplTypeId}
                    onChange={(e) => setTplTypeId(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs"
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
                    value={tplSlug}
                    onChange={(e) => setTplSlug(e.target.value)}
                    placeholder="leave-request"
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs"
                  />
                  <input
                    type="text"
                    required
                    value={tplName}
                    onChange={(e) => setTplName(e.target.value)}
                    placeholder="Leave Request Form"
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs"
                  />
                  <input
                    type="text"
                    value={tplDesc}
                    onChange={(e) => setTplDesc(e.target.value)}
                    placeholder="Optional description"
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs"
                  />
                  <button
                    type="submit"
                    disabled={saving}
                    className="w-full px-3 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium disabled:opacity-50"
                  >
                    Create Template
                  </button>
                </>
              )}
            </form>

            <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-200 bg-slate-50">
                <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wide">
                  Templates ({templates.length})
                </h3>
              </div>
              {templates.length === 0 ? (
                <p className="p-4 text-xs text-slate-500">No templates yet.</p>
              ) : (
                <div className="divide-y divide-slate-100">
                  {templates.map((tpl) =>
                    editingTemplate?.id === tpl.id ? (
                      <form
                        key={tpl.id}
                        onSubmit={handleUpdateTemplate}
                        className="p-3 space-y-2 bg-slate-50"
                      >
                        <select
                          value={editingTemplate.request_type_id}
                          onChange={(e) =>
                            setEditingTemplate((prev) => ({
                              ...prev,
                              request_type_id: e.target.value,
                            }))
                          }
                          className="w-full px-2 py-1 border border-slate-300 rounded text-xs bg-white"
                        >
                          {requestTypes.map((rt) => (
                            <option key={rt.id} value={rt.id}>
                              {rt.name}
                            </option>
                          ))}
                        </select>
                        <input
                          type="text"
                          required
                          value={editingTemplate.slug}
                          onChange={(e) =>
                            setEditingTemplate((prev) => ({ ...prev, slug: e.target.value }))
                          }
                          className="w-full px-2 py-1 border border-slate-300 rounded text-xs bg-white"
                        />
                        <input
                          type="text"
                          required
                          value={editingTemplate.name}
                          onChange={(e) =>
                            setEditingTemplate((prev) => ({ ...prev, name: e.target.value }))
                          }
                          className="w-full px-2 py-1 border border-slate-300 rounded text-xs bg-white"
                        />
                        <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
                          <input
                            type="checkbox"
                            checked={Boolean(editingTemplate.is_active)}
                            onChange={(e) =>
                              setEditingTemplate((prev) => ({
                                ...prev,
                                is_active: e.target.checked,
                              }))
                            }
                          />
                          Active
                        </label>
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => setEditingTemplate(null)}
                            className="px-2.5 py-1 rounded border border-slate-300 bg-white text-xs"
                          >
                            Cancel
                          </button>
                          <button
                            type="submit"
                            disabled={saving}
                            className="px-2.5 py-1 rounded bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs"
                          >
                            Save
                          </button>
                        </div>
                      </form>
                    ) : (
                      <div
                        key={tpl.id}
                        onClick={() => setSelectedTemplateId(tpl.id)}
                        className={`p-3.5 cursor-pointer flex items-center justify-between gap-2 ${
                          tpl.id === selectedTemplateId ? "bg-brand-aqua-soft/70" : "hover:bg-surface-canvas"
                        }`}
                      >
                        <div className="min-w-0">
                          <p className="text-xs font-semibold text-slate-900 truncate">
                            {tpl.name}
                          </p>
                          <p className="text-[11px] text-slate-500 truncate">
                            {tpl.slug} · {typeNameById[tpl.request_type_id] || "Type"}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                              tpl.is_active
                                ? "bg-emerald-100 text-emerald-700"
                                : "bg-slate-200 text-slate-600"
                            }`}
                          >
                            {tpl.is_active ? "Active" : "Inactive"}
                          </span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setEditingTemplate({ ...tpl });
                            }}
                            className="p-2 sm:p-1.5 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-600"
                            title="Edit template"
                            aria-label="Edit template"
                          >
                            <Edit3 className="w-3 h-3" />
                          </button>
                        </div>
                      </div>
                    )
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="lg:col-span-2">
            <FormBuilderPanel template={selectedTemplate} onPublished={loadData} />
          </div>
        </div>
      )}

      {activeTab === "workflows" && canManageTypes && (
        <WorkflowConfigPanel requestTypes={requestTypes} />
      )}
    </div>
  );
}

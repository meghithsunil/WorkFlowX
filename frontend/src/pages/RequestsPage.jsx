import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Clock,
  Download,
  Edit3,
  MessageSquare,
  Paperclip,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Upload,
  XCircle,
} from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import EmptyState from "../components/ui/EmptyState";
import Pagination from "../components/ui/Pagination";
import { useAuth } from "../context/AuthContext";

const PAGE_SIZE = 20;

const STATUS_FILTERS = [
  { key: "", label: "All" },
  { key: "DRAFT", label: "Draft" },
  { key: "SUBMITTED", label: "Submitted" },
  { key: "APPROVED", label: "Approved" },
  { key: "REJECTED", label: "Rejected" },
  { key: "WITHDRAWN", label: "Withdrawn" },
  { key: "CANCELLED", label: "Cancelled" },
];

const STATUS_BADGE_VARIANT = {
  DRAFT: "neutral",
  SUBMITTED: "info",
  APPROVED: "success",
  REJECTED: "danger",
  WITHDRAWN: "warning",
  CANCELLED: "neutral",
};

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function serializeFormData(fields, values) {
  const payload = {};
  for (const field of fields) {
    const raw = values[field.id];
    if (field.type === "file") {
      if (typeof raw === "string" && UUID_REGEX.test(raw.trim())) {
        payload[field.id] = raw.trim();
      } else if (Array.isArray(raw) && raw.every((v) => typeof v === "string" && UUID_REGEX.test(v.trim()))) {
        if (raw.length > 0) {
          payload[field.id] = raw.map((v) => v.trim());
        }
      }
      continue;
    }
    if (field.type === "checkbox") {
      payload[field.id] = Boolean(raw);
      continue;
    }
    if (field.type === "select" && field.multiple) {
      const selected = Array.isArray(raw) ? raw : [];
      if (
        field.min_selections !== undefined &&
        field.min_selections !== null &&
        selected.length < field.min_selections
      ) {
        return {
          error: `${field.label || field.id} requires at least ${field.min_selections} selection(s).`,
        };
      }
      if (
        field.max_selections !== undefined &&
        field.max_selections !== null &&
        selected.length > field.max_selections
      ) {
        return {
          error: `${field.label || field.id} allows at most ${field.max_selections} selection(s).`,
        };
      }
      if (selected.length > 0 || field.required) {
        payload[field.id] = selected;
      }
      continue;
    }
    if (raw === undefined || raw === null || raw === "") {
      continue;
    }
    if (field.type === "number") {
      payload[field.id] = Number(raw);
    } else {
      payload[field.id] = raw;
    }
  }
  return { payload };
}

function formatDisplayValue(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.length > 0 ? value.join(", ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function RequestsPage() {
  const {
    activeOrgId,
    activeOrganization,
    orgPermissions,
    refreshUnreadCount,
  } = useAuth();

  const isActiveOrg = Boolean(
    activeOrgId && activeOrganization?.status === "active"
  );
  const myMembershipId = activeOrganization?.membership_id || "";
  const permList = orgPermissions?.list || [];
  const canCancel = Boolean(orgPermissions?.cancelRequests);
  const canReadDepartments = Boolean(
    orgPermissions?.readOrganization || orgPermissions?.manageDepartments
  );
  const canCommentPerm =
    permList.includes("requests.comment.department") ||
    permList.includes("requests.comment.all");
  const canDownloadPerm =
    permList.includes("requests.attachments.read.department") ||
    permList.includes("requests.attachments.read.all");

  const [requests, setRequests] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState("");

  const [catalog, setCatalog] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [versionError, setVersionError] = useState("");

  const [title, setTitle] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [formValues, setFormValues] = useState({});
  const [creatingDraft, setCreatingDraft] = useState(false);

  const [expandedRequestId, setExpandedRequestId] = useState("");
  const [detailsById, setDetailsById] = useState({});
  const [commentDrafts, setCommentDrafts] = useState({});
  const [postingCommentId, setPostingCommentId] = useState("");
  const [uploadingDraftId, setUploadingDraftId] = useState("");
  const [uploadedByRequestId, setUploadedByRequestId] = useState({});

  const [editingDraft, setEditingDraft] = useState(null);
  const [loadingEditId, setLoadingEditId] = useState("");
  const [editError, setEditError] = useState("");
  const [savingDraft, setSavingDraft] = useState(false);

  const [pendingAction, setPendingAction] = useState(null);
  const [submittingAction, setSubmittingAction] = useState(false);

  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setRequests([]);
    setTotal(0);
    setPage(1);
    setStatusFilter("");
    setCatalog([]);
    setDepartments([]);
    setSelectedTemplateId("");
    setVersions([]);
    setSelectedVersionId("");
    setVersionError("");
    setTitle("");
    setDepartmentId("");
    setFormValues({});
    setExpandedRequestId("");
    setDetailsById({});
    setCommentDrafts({});
    setUploadedByRequestId({});
    setEditingDraft(null);
    setLoadingEditId("");
    setEditError("");
    setPendingAction(null);
    setError("");
    setSuccess("");
  }, [activeOrgId]);

  const load = useCallback(async () => {
    if (!isActiveOrg) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const reqParams = { page, page_size: PAGE_SIZE };
      if (statusFilter) {
        reqParams.status = statusFilter;
      }
      const [reqRes, catRes, deptRes] = await Promise.all([
        apiClient.get("/organization/requests", { params: reqParams }),
        apiClient.get("/organization/request-catalog/templates"),
        canReadDepartments
          ? apiClient.get("/organization/departments").catch(() => ({ data: [] }))
          : Promise.resolve({ data: [] }),
      ]);
      setRequests(Array.isArray(reqRes.data?.items) ? reqRes.data.items : []);
      setTotal(reqRes.data?.total ?? 0);

      const templates = Array.isArray(catRes.data) ? catRes.data : [];
      setCatalog(templates);
      setSelectedTemplateId((prev) => {
        if (prev && templates.some((t) => t.id === prev)) {
          return prev;
        }
        return templates[0]?.id || "";
      });

      const depts = Array.isArray(deptRes.data) ? deptRes.data : [];
      setDepartments(depts.filter((d) => d.is_active));
    } catch (err) {
      setError(extractApiError(err, "Failed to load requests."));
    } finally {
      setLoading(false);
    }
  }, [isActiveOrg, page, statusFilter, canReadDepartments]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    let ignore = false;
    if (!isActiveOrg || !selectedTemplateId) {
      setVersions([]);
      setSelectedVersionId("");
      setVersionError("");
      setLoadingVersions(false);
      return;
    }

    const fetchVersions = async () => {
      setLoadingVersions(true);
      setVersionError("");
      try {
        const res = await apiClient.get(
          `/organization/request-catalog/templates/${selectedTemplateId}/versions`
        );
        if (ignore) return;
        const list = Array.isArray(res.data) ? res.data : [];
        setVersions(list);
        if (list.length > 0) {
          const latest = list.reduce(
            (best, cur) => (cur.version_number > best.version_number ? cur : best),
            list[0]
          );
          setSelectedVersionId(latest.id);
        } else {
          setSelectedVersionId("");
        }
      } catch (err) {
        if (ignore) return;
        setVersions([]);
        setSelectedVersionId("");
        if (err?.response?.status !== 404) {
          setVersionError(extractApiError(err, "Failed to load template versions."));
        }
      } finally {
        if (!ignore) {
          setLoadingVersions(false);
        }
      }
    };

    fetchVersions();
    return () => {
      ignore = true;
    };
  }, [isActiveOrg, selectedTemplateId]);

  useEffect(() => {
    if (!pendingAction || submittingAction) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setPendingAction(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingAction, submittingAction]);

  useEffect(() => {
    if (!editingDraft || savingDraft) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setEditingDraft(null);
        setEditError("");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [editingDraft, savingDraft]);

  const activeVersion = versions.find((v) => v.id === selectedVersionId) || null;
  const fields = activeVersion?.form_definition?.fields || [];

  const loadRequestDetail = useCallback(async (requestId) => {
    if (!requestId) return;
    setDetailsById((prev) => ({
      ...prev,
      [requestId]: { ...(prev[requestId] || {}), loading: true, error: "" },
    }));

    const [detailRes, histRes, commRes] = await Promise.allSettled([
      apiClient.get(`/organization/requests/${requestId}`),
      apiClient.get(`/organization/requests/${requestId}/workflow-history`),
      apiClient.get(`/organization/requests/${requestId}/comments`, {
        params: { page: 1, page_size: 20 },
      }),
    ]);

    const detail =
      detailRes.status === "fulfilled" ? detailRes.value.data : null;
    const history =
      histRes.status === "fulfilled" && Array.isArray(histRes.value.data)
        ? histRes.value.data
        : [];
    const comments =
      commRes.status === "fulfilled" && Array.isArray(commRes.value.data?.items)
        ? commRes.value.data.items
        : [];

    const non403Errors = [detailRes, histRes, commRes]
      .filter(
        (r) => r.status === "rejected" && r.reason?.response?.status !== 403
      )
      .map((r) => extractApiError(r.reason, "Failed to load request details."));

    setDetailsById((prev) => ({
      ...prev,
      [requestId]: {
        loading: false,
        detail,
        history,
        comments,
        commentsForbidden:
          commRes.status === "rejected" && commRes.reason?.response?.status === 403,
        error: non403Errors[0] || "",
      },
    }));
  }, []);

  const toggleDetails = async (req) => {
    if (expandedRequestId === req.id) {
      setExpandedRequestId("");
      return;
    }
    setExpandedRequestId(req.id);
    await loadRequestDetail(req.id);
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!selectedVersionId || creatingDraft) return;
    setError("");
    setSuccess("");

    const serialized = serializeFormData(fields, formValues);
    if (serialized.error) {
      setError(serialized.error);
      return;
    }

    setCreatingDraft(true);
    try {
      await apiClient.post("/organization/requests", {
        template_version_id: selectedVersionId,
        title,
        form_data: serialized.payload,
        ...(departmentId ? { department_id: departmentId } : {}),
      });
      setTitle("");
      setDepartmentId("");
      setFormValues({});
      setSuccess("Request draft created.");
      setPage(1);
      await load();
    } catch (err) {
      setError(extractApiError(err, "Failed to create draft."));
    } finally {
      setCreatingDraft(false);
    }
  };

  const startEditDraft = async (req) => {
    if (loadingEditId) return;
    setError("");
    setSuccess("");
    setEditError("");
    setLoadingEditId(req.id);
    try {
      const detailRes = await apiClient.get(`/organization/requests/${req.id}`);
      const detail = detailRes.data;
      let tplFields = [];
      try {
        const verRes = await apiClient.get(
          `/organization/request-catalog/templates/${detail.template_id}/versions`
        );
        const verList = Array.isArray(verRes.data) ? verRes.data : [];
        const matched = verList.find((v) => v.id === detail.template_version_id);
        tplFields = matched?.form_definition?.fields || [];
      } catch {
        tplFields = [];
      }
      setEditingDraft({
        id: detail.id,
        title: detail.title,
        department_id: detail.department_id || "",
        form_data: { ...(detail.form_data || {}) },
        fields: tplFields,
      });
    } catch (err) {
      setError(extractApiError(err, "Failed to load draft for editing."));
    } finally {
      setLoadingEditId("");
    }
  };

  const handleSaveDraft = async (e) => {
    e.preventDefault();
    if (!editingDraft || savingDraft) return;
    setError("");
    setSuccess("");
    setEditError("");

    let nextFormData = editingDraft.form_data;
    if (editingDraft.fields.length > 0) {
      const serialized = serializeFormData(
        editingDraft.fields,
        editingDraft.form_data
      );
      if (serialized.error) {
        setEditError(serialized.error);
        return;
      }
      nextFormData = serialized.payload;
    }

    setSavingDraft(true);
    try {
      await apiClient.patch(`/organization/requests/${editingDraft.id}`, {
        title: editingDraft.title,
        form_data: nextFormData,
        department_id: editingDraft.department_id || null,
      });
      const editedId = editingDraft.id;
      setEditingDraft(null);
      setEditError("");
      setSuccess("Draft updated.");
      await load();
      if (expandedRequestId === editedId) {
        await loadRequestDetail(editedId);
      }
    } catch (err) {
      setEditError(extractApiError(err, "Failed to update draft."));
    } finally {
      setSavingDraft(false);
    }
  };

  const confirmLifecycleAction = async () => {
    if (!pendingAction || submittingAction) return;
    const { req, action } = pendingAction;
    setSubmittingAction(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post(`/organization/requests/${req.id}/${action}`);
      setPendingAction(null);
      setSuccess(`Request ${action} completed.`);
      await Promise.all([load(), refreshUnreadCount()]);
      if (expandedRequestId === req.id) {
        await loadRequestDetail(req.id);
      }
    } catch (err) {
      setPendingAction(null);
      setError(extractApiError(err, `Failed to ${action} request.`));
    } finally {
      setSubmittingAction(false);
    }
  };

  const handlePostComment = async (requestId) => {
    const body = (commentDrafts[requestId] || "").trim();
    if (!body || postingCommentId) return;
    setPostingCommentId(requestId);
    try {
      await apiClient.post(`/organization/requests/${requestId}/comments`, {
        body,
      });
      setCommentDrafts((prev) => ({ ...prev, [requestId]: "" }));
      await loadRequestDetail(requestId);
    } catch (err) {
      setDetailsById((prev) => ({
        ...prev,
        [requestId]: {
          ...(prev[requestId] || {}),
          error: extractApiError(err, "Failed to post comment."),
        },
      }));
    } finally {
      setPostingCommentId("");
    }
  };

  const handleUploadAttachment = async (requestId, file) => {
    if (!file || uploadingDraftId) return;
    setUploadingDraftId(requestId);
    setError("");
    setSuccess("");
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await apiClient.post(
        `/organization/requests/${requestId}/attachments`,
        formData,
        { headers: { "Content-Type": "multipart/form-data" } }
      );
      setUploadedByRequestId((prev) => ({
        ...prev,
        [requestId]: [...(prev[requestId] || []), res.data],
      }));
      setSuccess(
        `Attachment "${res.data.original_filename}" uploaded (ID: ${res.data.id}).`
      );
    } catch (err) {
      setError(extractApiError(err, "Failed to upload attachment."));
    } finally {
      setUploadingDraftId("");
    }
  };

  const handleDownloadAttachment = async (requestId, attachmentId, filename) => {
    setError("");
    try {
      const res = await apiClient.get(
        `/organization/requests/${requestId}/attachments/${attachmentId}`,
        { responseType: "blob" }
      );
      const url = window.URL.createObjectURL(res.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename || `attachment-${attachmentId}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(extractApiError(err, "Failed to download attachment."));
    }
  };

  if (!activeOrgId) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-6 text-sm text-slate-600">
        Select or create an organization to manage requests.
      </div>
    );
  }

  if (!isActiveOrg) {
    return (
      <div className="bg-amber-50 border border-amber-200 rounded-xl p-6 text-sm text-amber-900">
        <strong>{activeOrganization?.name}</strong> is currently{" "}
        <span className="font-semibold">{activeOrganization?.status}</span>.
        Requests are available once the organization is active.
      </div>
    );
  }

  const deptNameById = Object.fromEntries(departments.map((d) => [d.id, d.name]));
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">
          Requests
        </h1>
        <Button
          variant="secondary"
          size="sm"
          onClick={load}
          disabled={loading}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {error && <Alert variant="error">{error}</Alert>}
      {success && <Alert variant="success">{success}</Alert>}

      {!loading && catalog.length === 0 ? (
        <Card className="p-5 text-sm text-ink-muted">
          No published request templates are available in this organization yet.
        </Card>
      ) : (
        catalog.length > 0 && (
          <form
            onSubmit={handleCreate}
            className="bg-surface-card rounded-xl border border-surface-line shadow-card p-5 space-y-4"
          >
            <h2 className="text-base font-semibold text-brand-ocean flex items-center gap-2">
              <Plus className="w-4 h-4 text-brand-aqua" />
              New Request Draft
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">
                  Template
                </label>
                <select
                  value={selectedTemplateId}
                  onChange={(e) => {
                    setSelectedTemplateId(e.target.value);
                    setFormValues({});
                  }}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                >
                  {catalog.map((tpl) => (
                    <option key={tpl.id} value={tpl.id}>
                      {tpl.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">
                  Title
                </label>
                <input
                  type="text"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                  placeholder="Request title"
                />
              </div>
              {departments.length > 0 && (
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1">
                    Department (optional)
                  </label>
                  <select
                    value={departmentId}
                    onChange={(e) => setDepartmentId(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
                  >
                    <option value="">Auto-resolve department</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            {loadingVersions ? (
              <p className="text-xs text-slate-500">
                Loading published form version...
              </p>
            ) : versionError ? (
              <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg p-2.5">
                {versionError}
              </p>
            ) : !activeVersion ? (
              <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg p-2.5">
                No published version available for this template yet.
              </p>
            ) : (
              fields.length > 0 && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {fields.map((field) => (
                    <DynamicFormField
                      key={field.id}
                      idPrefix="create-field"
                      field={field}
                      value={formValues[field.id]}
                      onChange={(nextVal) =>
                        setFormValues((prev) => ({
                          ...prev,
                          [field.id]: nextVal,
                        }))
                      }
                    />
                  ))}
                </div>
              )
            )}

            <Button
              type="submit"
              variant="primary"
              disabled={!selectedVersionId || loadingVersions || creatingDraft}
              loading={creatingDraft}
            >
              {creatingDraft ? "Creating..." : "Create Draft"}
            </Button>
          </form>
        )
      )}

      <div className="flex flex-wrap gap-2">
        {STATUS_FILTERS.map((tab) => (
          <button
            key={tab.key || "all"}
            type="button"
            onClick={() => {
              setStatusFilter(tab.key);
              setPage(1);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
              statusFilter === tab.key
                ? "bg-brand-aqua text-white border-brand-aqua shadow-sm"
                : "bg-white text-ink border-surface-line hover:bg-brand-aqua-tint hover:border-brand-aqua-border"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <Card className="divide-y divide-surface-line overflow-hidden">
        {loading ? (
          <p className="p-5 text-sm text-ink-muted">Loading requests...</p>
        ) : requests.length === 0 ? (
          <EmptyState
            title={
              statusFilter
                ? `No ${statusFilter.toLowerCase()} requests found.`
                : "No requests available."
            }
            description="Create a new draft above or adjust the status filter."
          />
        ) : (
          requests.map((req) => {
            const isExpanded = expandedRequestId === req.id;
            const isOwnerMember =
              !myMembershipId || req.requester_membership_id === myMembershipId;
            const info = detailsById[req.id];
            const detail = info?.detail;
            const formEntries = Object.entries(detail?.form_data || {});
            const uploadedList = uploadedByRequestId[req.id] || [];
            const canDownload = isOwnerMember || canDownloadPerm;
            const canComment = isOwnerMember || canCommentPerm;

            const downloadableIds = [];
            if (canDownload && detail?.form_data) {
              for (const [k, v] of Object.entries(detail.form_data)) {
                if (typeof v === "string" && UUID_REGEX.test(v)) {
                  downloadableIds.push({ key: k, id: v });
                } else if (Array.isArray(v)) {
                  v.forEach((item) => {
                    if (typeof item === "string" && UUID_REGEX.test(item)) {
                      downloadableIds.push({ key: k, id: item });
                    }
                  });
                }
              }
            }

            return (
              <div key={req.id} className="p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="text-base font-semibold text-slate-900 break-words">
                      {req.title}
                    </h3>
                    <p className="text-xs text-slate-500 break-all">
                      ID: {req.id} &middot; Created{" "}
                      {new Date(req.created_at).toLocaleString()}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant={STATUS_BADGE_VARIANT[req.status] || "neutral"}
                      dot
                    >
                      {req.status}
                    </Badge>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => toggleDetails(req)}
                      aria-expanded={isExpanded}
                    >
                      {isExpanded ? (
                        <>
                          <ChevronUp className="w-3.5 h-3.5" />
                          Hide Details
                        </>
                      ) : (
                        <>
                          <ChevronDown className="w-3.5 h-3.5" />
                          Details
                        </>
                      )}
                    </Button>
                    {req.status === "DRAFT" && isOwnerMember && (
                      <>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={loadingEditId === req.id}
                          onClick={() => startEditDraft(req)}
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                          {loadingEditId === req.id ? "Loading..." : "Edit"}
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={submittingAction}
                          onClick={() =>
                            setPendingAction({ req, action: "submit" })
                          }
                        >
                          <Send className="w-3.5 h-3.5" />
                          Submit
                        </Button>
                      </>
                    )}
                    {req.status === "SUBMITTED" && isOwnerMember && (
                      <Button
                        variant="accent"
                        size="sm"
                        disabled={submittingAction}
                        onClick={() =>
                          setPendingAction({ req, action: "withdraw" })
                        }
                      >
                        <XCircle className="w-3.5 h-3.5" />
                        Withdraw
                      </Button>
                    )}
                    {(req.status === "DRAFT" || req.status === "SUBMITTED") &&
                      canCancel && (
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={submittingAction}
                          onClick={() =>
                            setPendingAction({ req, action: "cancel" })
                          }
                        >
                          <ShieldAlert className="w-3.5 h-3.5" />
                          Cancel
                        </Button>
                      )}
                  </div>
                </div>

                {isExpanded && (
                  <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-4">
                    {info?.loading ? (
                      <p className="text-xs text-slate-500">
                        Loading request details...
                      </p>
                    ) : (
                      <>
                        {info?.error && (
                          <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-800">
                            {info.error}
                          </div>
                        )}

                        {detail && (
                          <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                            <div>
                              <dt className="text-slate-500 font-medium">
                                Department
                              </dt>
                              <dd className="text-slate-900 mt-0.5">
                                {detail.department_id
                                  ? deptNameById[detail.department_id] ||
                                    detail.department_id
                                  : "—"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-slate-500 font-medium">
                                Submitted At
                              </dt>
                              <dd className="text-slate-900 mt-0.5">
                                {detail.submitted_at
                                  ? new Date(detail.submitted_at).toLocaleString()
                                  : "—"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-slate-500 font-medium">
                                Closed At
                              </dt>
                              <dd className="text-slate-900 mt-0.5">
                                {detail.closed_at
                                  ? new Date(detail.closed_at).toLocaleString()
                                  : "—"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-slate-500 font-medium">
                                Updated At
                              </dt>
                              <dd className="text-slate-900 mt-0.5">
                                {new Date(detail.updated_at).toLocaleString()}
                              </dd>
                            </div>
                          </dl>
                        )}

                        <div className="border-t border-slate-200 pt-3 space-y-2">
                          <h4 className="text-xs font-semibold text-slate-800">
                            Submitted Form Data
                          </h4>
                          {formEntries.length === 0 ? (
                            <p className="text-xs text-slate-500">
                              No form data recorded.
                            </p>
                          ) : (
                            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                              {formEntries.map(([key, val]) => (
                                <div
                                  key={key}
                                  className="bg-white rounded-lg border border-slate-200 p-2.5"
                                >
                                  <dt className="text-slate-500 font-mono">
                                    {key}
                                  </dt>
                                  <dd className="text-slate-900 mt-0.5 break-words">
                                    {formatDisplayValue(val)}
                                  </dd>
                                </div>
                              ))}
                            </dl>
                          )}
                        </div>

                        {(req.status === "DRAFT" && isOwnerMember) ||
                        uploadedList.length > 0 ||
                        downloadableIds.length > 0 ? (
                          <div className="border-t border-slate-200 pt-3 space-y-2">
                            <h4 className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                              <Paperclip className="w-3.5 h-3.5 text-brand-aqua" />
                              Attachments
                            </h4>
                            {req.status === "DRAFT" && isOwnerMember && (
                              <label className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-xs font-medium text-slate-700 cursor-pointer">
                                <Upload className="w-3.5 h-3.5" />
                                {uploadingDraftId === req.id
                                  ? "Uploading..."
                                  : "Upload Attachment to Draft"}
                                <input
                                  type="file"
                                  className="hidden"
                                  disabled={uploadingDraftId === req.id}
                                  onChange={(e) => {
                                    const f = e.target.files?.[0];
                                    e.target.value = "";
                                    if (f) handleUploadAttachment(req.id, f);
                                  }}
                                />
                              </label>
                            )}
                            {uploadedList.length > 0 && (
                              <div className="space-y-1">
                                {uploadedList.map((att) => (
                                  <div
                                    key={att.id}
                                    className="flex items-center justify-between gap-2 bg-white border border-slate-200 rounded-lg px-3 py-1.5 text-xs"
                                  >
                                    <span className="truncate">
                                      {att.original_filename} (
                                      <span className="font-mono">{att.id}</span>)
                                    </span>
                                    {canDownload && (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          handleDownloadAttachment(
                                            req.id,
                                            att.id,
                                            att.original_filename
                                          )
                                        }
                                        className="inline-flex items-center gap-1 text-brand-aqua hover:underline shrink-0"
                                      >
                                        <Download className="w-3 h-3" />
                                        Download
                                      </button>
                                    )}
                                  </div>
                                ))}
                              </div>
                            )}
                            {downloadableIds.length > 0 && (
                              <div className="flex flex-wrap gap-2">
                                {downloadableIds.map((item) => (
                                  <button
                                    key={`${item.key}-${item.id}`}
                                    type="button"
                                    onClick={() =>
                                      handleDownloadAttachment(req.id, item.id)
                                    }
                                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-xs text-slate-700"
                                  >
                                    <Download className="w-3 h-3" />
                                    {item.key}: {item.id.slice(0, 8)}...
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        ) : null}

                        <div className="border-t border-slate-200 pt-3 grid grid-cols-1 lg:grid-cols-2 gap-4">
                          <div className="space-y-2">
                            <h4 className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                              <Clock className="w-3.5 h-3.5 text-brand-aqua" />
                              Workflow Timeline
                            </h4>
                            {(info?.history || []).length === 0 ? (
                              <p className="text-xs text-slate-500">
                                No history events yet.
                              </p>
                            ) : (
                              <div className="space-y-1.5 max-h-44 overflow-y-auto">
                                {info.history.map((ev, idx) => (
                                  <div
                                    key={idx}
                                    className="text-xs text-slate-600 bg-white border border-slate-200 rounded-lg px-2.5 py-1.5 flex flex-col sm:flex-row sm:justify-between gap-1 sm:gap-2"
                                  >
                                    <span className="min-w-0 break-words">
                                      <strong className="text-slate-800">
                                        {ev.event_type}
                                      </strong>
                                      {ev.step_label ? ` — ${ev.step_label}` : ""}
                                      {ev.actor?.display_name
                                        ? ` (${ev.actor.display_name})`
                                        : ""}
                                    </span>
                                    <span className="text-slate-400 shrink-0">
                                      {new Date(ev.occurred_at).toLocaleString()}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>

                          <div className="space-y-2">
                            <h4 className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                              <MessageSquare className="w-3.5 h-3.5 text-brand-aqua" />
                              Comments
                            </h4>
                            {info?.commentsForbidden ? (
                              <p className="text-xs text-slate-500">
                                Comments are unavailable for your permissions.
                              </p>
                            ) : (
                              <>
                                {(info?.comments || []).length === 0 ? (
                                  <p className="text-xs text-slate-500">
                                    No comments yet.
                                  </p>
                                ) : (
                                  <div className="space-y-1.5 max-h-44 overflow-y-auto">
                                    {info.comments.map((c) => (
                                      <div
                                        key={c.id}
                                        className="text-xs bg-white border border-slate-200 rounded-lg p-2.5"
                                      >
                                        <p className="text-slate-800">{c.body}</p>
                                        <p className="text-[11px] text-slate-400 mt-1">
                                          {new Date(c.created_at).toLocaleString()}
                                        </p>
                                      </div>
                                    ))}
                                  </div>
                                )}
                                {canComment && (
                                  <div className="flex gap-2 pt-1">
                                    <input
                                      type="text"
                                      value={commentDrafts[req.id] || ""}
                                      onChange={(e) =>
                                        setCommentDrafts((prev) => ({
                                          ...prev,
                                          [req.id]: e.target.value,
                                        }))
                                      }
                                      placeholder="Add a comment..."
                                      className="flex-1 min-w-0 px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                                    />
                                    <Button
                                      variant="primary"
                                      size="sm"
                                      disabled={
                                        postingCommentId === req.id ||
                                        !(commentDrafts[req.id] || "").trim()
                                      }
                                      onClick={() => handlePostComment(req.id)}
                                    >
                                      <Send className="w-3 h-3" />
                                      Post
                                    </Button>
                                  </div>
                                )}
                              </>
                            )}
                          </div>
                        </div>
                      </>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </Card>

      {total > 0 && (
        <Pagination
          page={page}
          totalPages={totalPages}
          total={total}
          onPageChange={setPage}
          disabled={loading}
        />
      )}

      {editingDraft && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="edit-draft-modal-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <form
            onSubmit={handleSaveDraft}
            className="w-full max-w-2xl max-h-[90dvh] flex flex-col bg-surface-card rounded-xl border border-surface-line shadow-xl overflow-hidden"
          >
            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 shrink-0">
              <h2
                id="edit-draft-modal-title"
                className="text-base font-semibold text-slate-900"
              >
                Edit Draft
              </h2>
              <button
                type="button"
                disabled={savingDraft}
                onClick={() => {
                  setEditingDraft(null);
                  setEditError("");
                }}
                className="text-xs text-slate-500 hover:text-slate-700 disabled:opacity-50"
              >
                Cancel Edit
              </button>
            </div>

            <div className="px-6 py-4 space-y-4 overflow-y-auto flex-1">
              {editError && (
                <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-sm text-rose-700">
                  {editError}
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor="edit-draft-title"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Title
                  </label>
                  <input
                    id="edit-draft-title"
                    type="text"
                    required
                    value={editingDraft.title}
                    onChange={(e) =>
                      setEditingDraft((prev) => ({
                        ...prev,
                        title: e.target.value,
                      }))
                    }
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                  />
                </div>
                {departments.length > 0 && (
                  <div>
                    <label
                      htmlFor="edit-draft-department"
                      className="block text-sm font-medium text-slate-700 mb-1"
                    >
                      Department (optional)
                    </label>
                    <select
                      id="edit-draft-department"
                      value={editingDraft.department_id}
                      onChange={(e) =>
                        setEditingDraft((prev) => ({
                          ...prev,
                          department_id: e.target.value,
                        }))
                      }
                      className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
                    >
                      <option value="">Auto-resolve department</option>
                      {departments.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>

              {editingDraft.fields.length > 0 && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {editingDraft.fields.map((field) => (
                    <DynamicFormField
                      key={field.id}
                      idPrefix="edit-field"
                      field={field}
                      value={editingDraft.form_data[field.id]}
                      onChange={(nextVal) =>
                        setEditingDraft((prev) => ({
                          ...prev,
                          form_data: {
                            ...prev.form_data,
                            [field.id]: nextVal,
                          },
                        }))
                      }
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 px-6 py-4 border-t border-surface-line bg-surface-canvas shrink-0">
              <Button
                variant="secondary"
                size="sm"
                disabled={savingDraft}
                onClick={() => {
                  setEditingDraft(null);
                  setEditError("");
                }}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                loading={savingDraft}
              >
                {savingDraft ? "Saving..." : "Save Draft"}
              </Button>
            </div>
          </form>
        </div>
      )}

      {pendingAction && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="request-action-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-surface-card rounded-xl border border-surface-line shadow-xl p-5 sm:p-6 space-y-4">
            <h2
              id="request-action-confirm-title"
              className="text-base font-semibold text-brand-ocean capitalize"
            >
              Confirm {pendingAction.action} Request
            </h2>
            <p className="text-sm text-ink-muted">
              {pendingAction.action === "submit"
                ? `Submit "${pendingAction.req.title}" for processing/approval?`
                : pendingAction.action === "withdraw"
                  ? `Withdraw "${pendingAction.req.title}"? Pending approval tasks will be cancelled.`
                  : `Cancel "${pendingAction.req.title}" as an authorized administrator?`}
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={submittingAction}
                onClick={() => setPendingAction(null)}
              >
                Cancel
              </Button>
              <Button
                variant={
                  pendingAction.action === "submit"
                    ? "primary"
                    : pendingAction.action === "withdraw"
                      ? "accent"
                      : "danger"
                }
                size="sm"
                loading={submittingAction}
                onClick={confirmLifecycleAction}
              >
                {submittingAction
                  ? "Processing..."
                  : `Confirm ${pendingAction.action}`}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function DynamicFormField({ field, value, onChange, idPrefix = "field" }) {
  const inputId = `${idPrefix}-${field.id}`;
  const isFullWidth = field.type === "textarea";

  return (
    <div className={isFullWidth ? "md:col-span-2" : ""}>
      {field.type !== "checkbox" && (
        <label
          htmlFor={inputId}
          className="block text-sm font-medium text-slate-700 mb-1"
        >
          {field.label || field.id}
          {field.required && <span className="text-rose-500"> *</span>}
        </label>
      )}

      {field.type === "textarea" ? (
        <textarea
          id={inputId}
          rows={3}
          required={Boolean(field.required)}
          minLength={field.min_length ?? undefined}
          maxLength={field.max_length ?? undefined}
          value={value ?? ""}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
        />
      ) : field.type === "number" ? (
        <input
          id={inputId}
          type="number"
          step="any"
          required={Boolean(field.required)}
          min={field.minimum ?? undefined}
          max={field.maximum ?? undefined}
          value={value ?? ""}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
        />
      ) : field.type === "date" ? (
        <input
          id={inputId}
          type="date"
          required={Boolean(field.required)}
          value={value ?? ""}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
        />
      ) : field.type === "select" ? (
        field.multiple ? (
          <select
            id={inputId}
            multiple
            required={Boolean(field.required)}
            value={Array.isArray(value) ? value : []}
            onChange={(e) =>
              onChange(Array.from(e.target.selectedOptions, (opt) => opt.value))
            }
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white min-h-[96px]"
          >
            {(field.options || []).map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        ) : (
          <select
            id={inputId}
            required={Boolean(field.required)}
            value={value ?? ""}
            onChange={(e) => onChange(e.target.value)}
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
          >
            <option value="">Select {field.label || field.id}...</option>
            {(field.options || []).map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        )
      ) : field.type === "checkbox" ? (
        <label
          htmlFor={inputId}
          className="inline-flex items-center gap-2 text-sm font-medium text-slate-700 pt-1"
        >
          <input
            id={inputId}
            type="checkbox"
            required={Boolean(field.required)}
            checked={Boolean(value)}
            onChange={(e) => onChange(e.target.checked)}
            className="rounded border-surface-line text-brand-aqua focus:ring-brand-aqua"
          />
          <span>
            {field.label || field.id}
            {field.required && <span className="text-rose-500"> *</span>}
          </span>
        </label>
      ) : field.type === "file" ? (
        <div className="space-y-1">
          <input
            id={inputId}
            type="text"
            value={Array.isArray(value) ? value.join(", ") : value ?? ""}
            onChange={(e) => {
              const raw = e.target.value;
              if (field.multiple) {
                onChange(
                  raw
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean)
                );
              } else {
                onChange(raw);
              }
            }}
            placeholder={
              field.multiple
                ? "Uploaded attachment UUID(s), comma-separated"
                : "Uploaded attachment UUID (optional on draft)"
            }
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs font-mono bg-white"
          />
          <p className="text-xs text-slate-500">
            Create the draft first, upload attachment(s) in Draft Details, then
            paste the attachment UUID(s) here if required.
          </p>
        </div>
      ) : (
        <input
          id={inputId}
          type="text"
          required={Boolean(field.required)}
          minLength={field.min_length ?? undefined}
          maxLength={field.max_length ?? undefined}
          value={value ?? ""}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
        />
      )}
    </div>
  );
}

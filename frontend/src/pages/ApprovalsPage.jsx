import { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  MessageSquare,
  RefreshCw,
  Send,
  X,
} from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import EmptyState from "../components/ui/EmptyState";
import Modal from "../components/ui/Modal";
import Pagination from "../components/ui/Pagination";
import { useAuth } from "../context/AuthContext";

const PAGE_SIZE = 20;

function formatFieldValue(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.length > 0 ? value.join(", ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function ApprovalsPage() {
  const { activeOrgId, orgPermissions, refreshUnreadCount } = useAuth();
  const permList = orgPermissions?.list || [];
  const canReadRequestDetails =
    permList.includes("requests.read.department") ||
    permList.includes("requests.read.all");
  const canCommentRequest =
    permList.includes("requests.comment.department") ||
    permList.includes("requests.comment.all");
  const canReadDepartments = Boolean(
    orgPermissions?.readOrganization || orgPermissions?.manageDepartments
  );

  const [tasks, setTasks] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [deptNameById, setDeptNameById] = useState({});
  const [expandedTaskId, setExpandedTaskId] = useState("");
  const [detailsByRequestId, setDetailsByRequestId] = useState({});
  const [commentDrafts, setCommentDrafts] = useState({});
  const [postingCommentId, setPostingCommentId] = useState("");

  const [pendingDecision, setPendingDecision] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!activeOrgId) return;
    setLoading(true);
    setError("");
    try {
      const [tasksRes, deptsRes] = await Promise.all([
        apiClient.get("/organization/approval-tasks", {
          params: { page, page_size: PAGE_SIZE },
        }),
        canReadDepartments
          ? apiClient.get("/organization/departments").catch(() => ({ data: [] }))
          : Promise.resolve({ data: [] }),
      ]);
      setTasks(Array.isArray(tasksRes.data?.items) ? tasksRes.data.items : []);
      setTotal(tasksRes.data?.total ?? 0);
      const depts = Array.isArray(deptsRes.data) ? deptsRes.data : [];
      setDeptNameById(Object.fromEntries(depts.map((d) => [d.id, d.name])));
    } catch (err) {
      setError(extractApiError(err, "Failed to load approval tasks."));
    } finally {
      setLoading(false);
    }
  }, [activeOrgId, page, canReadDepartments]);

  useEffect(() => {
    setPage(1);
    setExpandedTaskId("");
    setDetailsByRequestId({});
  }, [activeOrgId]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!pendingDecision || submitting) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setPendingDecision(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingDecision, submitting]);

  const loadRequestExtras = useCallback(
    async (requestId) => {
      if (!requestId || !canReadRequestDetails) return;
      setDetailsByRequestId((prev) => ({
        ...prev,
        [requestId]: {
          ...(prev[requestId] || {}),
          loading: true,
          error: "",
        },
      }));

      const [histRes, commRes] = await Promise.allSettled([
        apiClient.get(`/organization/requests/${requestId}/workflow-history`),
        apiClient.get(`/organization/requests/${requestId}/comments`, {
          params: { page: 1, page_size: 20 },
        }),
      ]);

      const history =
        histRes.status === "fulfilled" && Array.isArray(histRes.value.data)
          ? histRes.value.data
          : [];
      const comments =
        commRes.status === "fulfilled" &&
        Array.isArray(commRes.value.data?.items)
          ? commRes.value.data.items
          : [];

      const non403Errors = [histRes, commRes]
        .filter(
          (r) =>
            r.status === "rejected" && r.reason?.response?.status !== 403
        )
        .map((r) => extractApiError(r.reason, "Unable to load request details."));

      setDetailsByRequestId((prev) => ({
        ...prev,
        [requestId]: {
          loading: false,
          history,
          comments,
          forbidden:
            (histRes.status === "rejected" &&
              histRes.reason?.response?.status === 403) ||
            (commRes.status === "rejected" &&
              commRes.reason?.response?.status === 403),
          error: non403Errors[0] || "",
        },
      }));
    },
    [canReadRequestDetails]
  );

  const toggleExpand = async (task) => {
    if (expandedTaskId === task.id) {
      setExpandedTaskId("");
      return;
    }
    setExpandedTaskId(task.id);
    if (task.request?.id && canReadRequestDetails) {
      await loadRequestExtras(task.request.id);
    }
  };

  const handlePostComment = async (requestId) => {
    const body = (commentDrafts[requestId] || "").trim();
    if (!body || !canCommentRequest) return;
    setPostingCommentId(requestId);
    try {
      await apiClient.post(`/organization/requests/${requestId}/comments`, {
        body,
      });
      setCommentDrafts((prev) => ({ ...prev, [requestId]: "" }));
      await loadRequestExtras(requestId);
    } catch (err) {
      setDetailsByRequestId((prev) => ({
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

  const confirmDecision = async () => {
    if (!pendingDecision || submitting) return;
    const { task, action } = pendingDecision;
    setSubmitting(true);
    setError("");
    try {
      await apiClient.post(`/organization/approval-tasks/${task.id}/${action}`);
      setPendingDecision(null);
      if (expandedTaskId === task.id) {
        setExpandedTaskId("");
      }
      await Promise.all([load(), refreshUnreadCount()]);
    } catch (err) {
      setPendingDecision(null);
      setError(extractApiError(err, `Failed to ${action} task.`));
    } finally {
      setSubmitting(false);
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">
            Pending Approvals
          </h1>
          <p className="text-sm text-ink-muted mt-0.5">
            Review submitted request details before approving or rejecting.
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          onClick={load}
          disabled={loading || submitting}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {error && <Alert variant="error">{error}</Alert>}

      <Card className="divide-y divide-surface-line overflow-hidden">
        {loading ? (
          <p className="p-5 text-sm text-ink-muted">Loading tasks...</p>
        ) : tasks.length === 0 ? (
          <EmptyState
            icon={Check}
            title="No pending approval tasks"
            description="You are all caught up. New tasks requiring your decision will appear here."
          />
        ) : (
          tasks.map((task) => {
            const isExpanded = expandedTaskId === task.id;
            const req = task.request || {};
            const formEntries = Object.entries(req.form_data || {});
            const extras = req.id ? detailsByRequestId[req.id] : null;
            const deptLabel = req.department_id
              ? deptNameById[req.department_id] || req.department_id
              : "—";

            return (
              <div key={task.id} className="p-4 sm:p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-base font-semibold text-ink break-words">
                        {req.title || "Request"}
                      </h3>
                      <Badge variant="brand" dot>
                        {task.status || "PENDING"}
                      </Badge>
                    </div>
                    <p className="text-xs text-ink-muted mt-1 break-words">
                      Step {task.step?.sequence_number}: {task.step?.label} &middot;
                      Scope: {task.step?.approver_scope}
                      {req.submitted_at
                        ? ` · Submitted ${new Date(req.submitted_at).toLocaleString()}`
                        : ""}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => toggleExpand(task)}
                      aria-expanded={isExpanded}
                    >
                      {isExpanded ? (
                        <>
                          <ChevronUp className="w-4 h-4" />
                          Hide Details
                        </>
                      ) : (
                        <>
                          <ChevronDown className="w-4 h-4" />
                          Details
                        </>
                      )}
                    </Button>
                    <Button
                      variant="success"
                      size="sm"
                      disabled={submitting}
                      onClick={() => setPendingDecision({ task, action: "approve" })}
                    >
                      <Check className="w-4 h-4" />
                      Approve
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={submitting}
                      onClick={() => setPendingDecision({ task, action: "reject" })}
                    >
                      <X className="w-4 h-4" />
                      Reject
                    </Button>
                  </div>
                </div>

                {isExpanded && (
                  <div className="bg-surface-canvas rounded-xl border border-surface-line p-4 space-y-4">
                    <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                      <div>
                        <dt className="text-ink-muted font-medium">Request ID</dt>
                        <dd className="text-ink font-mono mt-0.5 break-all">
                          {req.id || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-ink-muted font-medium">Request Status</dt>
                        <dd className="text-ink mt-0.5">{req.status || "—"}</dd>
                      </div>
                      <div>
                        <dt className="text-ink-muted font-medium">Submitted At</dt>
                        <dd className="text-ink mt-0.5 tabular-nums">
                          {req.submitted_at
                            ? new Date(req.submitted_at).toLocaleString()
                            : "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-ink-muted font-medium">Department</dt>
                        <dd className="text-ink mt-0.5">{deptLabel}</dd>
                      </div>
                    </dl>

                    <div className="border-t border-surface-line pt-3 space-y-2">
                      <h4 className="text-xs font-semibold text-brand-ocean">
                        Submitted Form Data
                      </h4>
                      {formEntries.length === 0 ? (
                        <p className="text-xs text-ink-muted">
                          No form data submitted.
                        </p>
                      ) : (
                        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                          {formEntries.map(([key, val]) => (
                            <div
                              key={key}
                              className="bg-surface-card rounded-lg border border-surface-line p-2.5"
                            >
                              <dt className="text-ink-muted font-mono">{key}</dt>
                              <dd className="text-ink mt-0.5 break-words">
                                {formatFieldValue(val)}
                              </dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </div>

                    {!canReadRequestDetails ? (
                      <p className="text-xs text-ink-muted border-t border-surface-line pt-3">
                        Comments and workflow history require request read
                        permission.
                      </p>
                    ) : extras?.loading ? (
                      <p className="text-xs text-ink-muted border-t border-surface-line pt-3">
                        Loading comments and workflow history...
                      </p>
                    ) : (
                      <div className="border-t border-surface-line pt-3 grid grid-cols-1 lg:grid-cols-2 gap-4">
                        {extras?.error && (
                          <div className="lg:col-span-2">
                            <Alert variant="warning">{extras.error}</Alert>
                          </div>
                        )}

                        <div className="space-y-2">
                          <h4 className="text-xs font-semibold text-brand-ocean flex items-center gap-1.5">
                            <Clock className="w-3.5 h-3.5 text-brand-aqua" />
                            Workflow History
                          </h4>
                          {(extras?.history || []).length === 0 ? (
                            <p className="text-xs text-ink-muted">
                              No history events available.
                            </p>
                          ) : (
                            <div className="space-y-1.5 max-h-44 overflow-y-auto">
                              {extras.history.map((ev, idx) => (
                                <div
                                  key={idx}
                                  className="text-xs text-ink-muted bg-surface-card border border-surface-line rounded-lg px-2.5 py-1.5 flex flex-col sm:flex-row sm:justify-between gap-1 sm:gap-2"
                                >
                                  <span className="min-w-0 break-words">
                                    <strong className="text-ink">
                                      {ev.event_type}
                                    </strong>
                                    {ev.step_label ? ` — ${ev.step_label}` : ""}
                                    {ev.actor?.display_name
                                      ? ` (${ev.actor.display_name})`
                                      : ""}
                                  </span>
                                  <span className="text-ink-muted shrink-0 tabular-nums">
                                    {new Date(ev.occurred_at).toLocaleString()}
                                  </span>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>

                        <div className="space-y-2">
                          <h4 className="text-xs font-semibold text-brand-ocean flex items-center gap-1.5">
                            <MessageSquare className="w-3.5 h-3.5 text-brand-aqua" />
                            Comments
                          </h4>
                          {(extras?.comments || []).length === 0 ? (
                            <p className="text-xs text-ink-muted">No comments yet.</p>
                          ) : (
                            <div className="space-y-1.5 max-h-44 overflow-y-auto">
                              {extras.comments.map((c) => (
                                <div
                                  key={c.id}
                                  className="text-xs bg-surface-card border border-surface-line rounded-lg p-2.5"
                                >
                                  <p className="text-ink break-words">{c.body}</p>
                                  <p className="text-[11px] text-ink-muted mt-1 tabular-nums">
                                    {new Date(c.created_at).toLocaleString()}
                                  </p>
                                </div>
                              ))}
                            </div>
                          )}

                          {canCommentRequest && req.id && (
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
                                className="flex-1 min-w-0 px-2.5 py-1.5 border border-surface-line rounded-lg text-xs bg-white text-ink placeholder:text-ink-muted focus:border-brand-aqua focus:outline-none focus:ring-2 focus:ring-brand-aqua/25"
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
                        </div>
                      </div>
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
          disabled={loading || submitting}
        />
      )}

      <Modal
        open={Boolean(pendingDecision)}
        title={
          pendingDecision?.action === "approve"
            ? "Confirm Approval"
            : "Confirm Rejection"
        }
        onClose={() => setPendingDecision(null)}
        disableClose={submitting}
        size="md"
        footer={
          <>
            <Button
              variant="secondary"
              size="sm"
              disabled={submitting}
              onClick={() => setPendingDecision(null)}
            >
              Cancel
            </Button>
            <Button
              variant={pendingDecision?.action === "approve" ? "success" : "danger"}
              size="sm"
              loading={submitting}
              onClick={confirmDecision}
            >
              {submitting
                ? "Submitting..."
                : pendingDecision?.action === "approve"
                  ? "Confirm Approve"
                  : "Confirm Reject"}
            </Button>
          </>
        }
      >
        {pendingDecision && (
          <p className="text-sm text-ink-muted">
            {pendingDecision.action === "approve"
              ? `Approve "${pendingDecision.task.request?.title || "Request"}" at step "${pendingDecision.task.step?.label || ""}"?`
              : `Reject "${pendingDecision.task.request?.title || "Request"}" at step "${pendingDecision.task.step?.label || ""}"? This will reject the request.`}
          </p>
        )}
      </Modal>
    </div>
  );
}

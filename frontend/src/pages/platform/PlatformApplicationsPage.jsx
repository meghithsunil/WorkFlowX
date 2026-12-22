import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ClipboardList,
  RefreshCw,
  X,
  XCircle,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

export default function PlatformApplicationsPage() {
  const [applications, setApplications] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [pendingDecision, setPendingDecision] = useState(null);
  const [rejectionReason, setRejectionReason] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadApplications = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiClient.get("/platform/organization-applications");
      setApplications(Array.isArray(res.data) ? res.data : []);
    } catch (err) {
      setError(extractApiError(err, "Failed to load organization applications."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadApplications();
  }, [loadApplications]);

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

  const openDecisionModal = (application, type) => {
    setActionError("");
    setRejectionReason("");
    setPendingDecision({ application, type });
  };

  const confirmDecision = async () => {
    if (!pendingDecision) return;
    const { application, type } = pendingDecision;
    if (type === "reject" && !rejectionReason.trim()) {
      setActionError("A rejection reason is required.");
      return;
    }

    setSubmitting(true);
    setActionError("");
    try {
      if (type === "approve") {
        await apiClient.post(
          `/platform/organization-applications/${application.id}/approve`
        );
      } else {
        await apiClient.post(
          `/platform/organization-applications/${application.id}/reject`,
          { reason: rejectionReason.trim() }
        );
      }
      setPendingDecision(null);
      setRejectionReason("");
      await loadApplications();
    } catch (err) {
      setActionError(extractApiError(err, `Failed to ${type} application.`));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">
            Organization Applications
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Review pending enterprise onboarding applications.
          </p>
        </div>
        <button
          type="button"
          onClick={loadApplications}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 flex items-center gap-3 text-sm text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {actionError && !pendingDecision && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 flex items-center justify-between gap-3 text-sm text-rose-700">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{actionError}</span>
          </div>
          <button
            type="button"
            onClick={() => setActionError("")}
            aria-label="Dismiss error"
            className="text-rose-500 hover:text-rose-700 p-1"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        {loading ? (
          <div className="p-8 text-center text-sm text-slate-500">
            Loading pending applications...
          </div>
        ) : applications.length === 0 ? (
          <div className="p-8 text-center space-y-2">
            <ClipboardList className="w-8 h-8 text-slate-300 mx-auto" />
            <p className="text-sm text-slate-500">
              No pending enterprise applications to review.
            </p>
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {applications.map((app) => (
              <div
                key={app.id}
                className="p-5 flex flex-wrap items-center justify-between gap-4"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold text-slate-900 break-words">
                      {app.company_name}
                    </h2>
                    <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-amber-50 text-amber-700 border border-amber-200 shrink-0">
                      {app.status}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600 break-words">
                    Company email: {app.company_email}
                    {app.company_phone ? ` · Phone: ${app.company_phone}` : ""}
                    {app.website ? ` · ${app.website}` : ""}
                  </p>
                  <p className="text-xs text-slate-500 break-words">
                    Applicant: {app.applicant_name} ({app.applicant_email}) · Submitted{" "}
                    {new Date(app.submitted_at).toLocaleString()}
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => openDecisionModal(app, "approve")}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    Approve
                  </button>
                  <button
                    type="button"
                    onClick={() => openDecisionModal(app, "reject")}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-xs font-medium text-white"
                  >
                    <XCircle className="w-3.5 h-3.5" />
                    Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {pendingDecision && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="app-decision-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl p-5 sm:p-6 space-y-4">
            <h2
              id="app-decision-confirm-title"
              className="text-base font-semibold text-slate-900"
            >
              {pendingDecision.type === "approve"
                ? "Confirm Application Approval"
                : "Confirm Application Rejection"}
            </h2>
            <p className="text-sm text-slate-600">
              {pendingDecision.type === "approve"
                ? `Approve "${pendingDecision.application.company_name}" and provision an active organization for ${pendingDecision.application.applicant_email}?`
                : `Reject the application for "${pendingDecision.application.company_name}"?`}
            </p>

            {pendingDecision.type === "reject" && (
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Rejection Reason
                </label>
                <textarea
                  rows={3}
                  value={rejectionReason}
                  onChange={(e) => setRejectionReason(e.target.value)}
                  placeholder="Provide a reason for rejection..."
                  className="w-full px-3 py-2 border border-surface-line rounded-lg text-sm focus:border-brand-aqua focus:outline-none focus:ring-2 focus:ring-brand-aqua/25"
                />
              </div>
            )}

            {actionError && (
              <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg p-2.5">
                {actionError}
              </p>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setPendingDecision(null)}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={confirmDecision}
                className={`px-4 py-2 rounded-lg text-xs font-medium text-white disabled:opacity-50 ${
                  pendingDecision.type === "approve"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : "bg-rose-600 hover:bg-rose-700"
                }`}
              >
                {submitting
                  ? "Submitting..."
                  : pendingDecision.type === "approve"
                    ? "Confirm Approve"
                    : "Confirm Reject"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

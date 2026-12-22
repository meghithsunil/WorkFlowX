import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Building2,
  CheckCircle2,
  Eye,
  PauseCircle,
  RefreshCw,
  X,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

const FILTER_TABS = [
  { key: "", label: "All organizations" },
  { key: "pending_verification", label: "Pending verification" },
  { key: "active", label: "Active" },
  { key: "suspended", label: "Suspended" },
];

const STATUS_BADGES = {
  pending_verification: "bg-amber-50 text-amber-700 border-amber-200",
  active: "bg-emerald-50 text-emerald-700 border-emerald-200",
  suspended: "bg-rose-50 text-rose-700 border-rose-200",
};

const PAGE_SIZE = 10;

export default function PlatformOrganizationsPage() {
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [selectedOrg, setSelectedOrg] = useState(null);
  const [pendingAction, setPendingAction] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const loadOrganizations = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = { page, page_size: PAGE_SIZE };
      if (statusFilter) {
        params.status = statusFilter;
      }
      const res = await apiClient.get("/platform/organizations", { params });
      setItems(Array.isArray(res.data?.items) ? res.data.items : []);
      setTotal(res.data?.total ?? 0);
    } catch (err) {
      setError(extractApiError(err, "Failed to load organizations."));
    } finally {
      setLoading(false);
    }
  }, [page, statusFilter]);

  useEffect(() => {
    loadOrganizations();
  }, [loadOrganizations]);

  useEffect(() => {
    if ((!pendingAction && !selectedOrg) || submitting) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        if (pendingAction) {
          setActionError("");
          setPendingAction(null);
        } else if (selectedOrg) {
          setSelectedOrg(null);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingAction, selectedOrg, submitting]);

  const handleFilterChange = (nextStatus) => {
    setStatusFilter(nextStatus);
    setPage(1);
  };

  const confirmAction = async () => {
    if (!pendingAction) return;
    setSubmitting(true);
    setActionError("");
    const { org, type } = pendingAction;
    try {
      const res = await apiClient.post(`/platform/organizations/${org.id}/${type}`);
      if (selectedOrg?.id === org.id) {
        setSelectedOrg(res.data);
      }
      setPendingAction(null);
      await loadOrganizations();
    } catch (err) {
      setActionError(extractApiError(err, `Failed to ${type} organization.`));
    } finally {
      setSubmitting(false);
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">Organizations</h1>
          <p className="text-sm text-slate-500 mt-1">
            Review organization details, activate verified tenants, or suspend active tenants.
          </p>
        </div>
        <button
          type="button"
          onClick={loadOrganizations}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <div className="flex flex-wrap gap-2">
        {FILTER_TABS.map((tab) => (
          <button
            key={tab.key || "all"}
            type="button"
            onClick={() => handleFilterChange(tab.key)}
            className={`px-3.5 py-2 rounded-lg text-xs font-medium border transition-colors ${
              statusFilter === tab.key
                ? "bg-brand-aqua text-white border-brand-aqua shadow-sm"
                : "bg-white text-ink border-surface-line hover:bg-brand-aqua-tint hover:border-brand-aqua-border"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 flex items-center gap-3 text-sm text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {actionError && !pendingAction && (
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
            Loading organizations...
          </div>
        ) : items.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No organizations match the selected filter.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-surface-canvas border-b border-surface-line text-xs font-semibold text-ink-muted">
                  <th className="px-5 py-3">Organization</th>
                  <th className="px-5 py-3">Company Email</th>
                  <th className="px-5 py-3">Mode</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {items.map((org) => {
                  const canActivate =
                    org.status === "pending_verification" || org.status === "suspended";
                  const canSuspend = org.status === "active";
                  return (
                    <tr key={org.id} className="hover:bg-brand-aqua-tint/40 transition-colors">
                      <td className="px-5 py-3.5">
                        <div className="font-medium text-slate-900">{org.name}</div>
                        <div className="text-xs text-slate-500">{org.slug}</div>
                      </td>
                      <td className="px-5 py-3.5 text-slate-600 break-all">
                        {org.company_email || "—"}
                      </td>
                      <td className="px-5 py-3.5 text-slate-600">
                        {org.registration_mode || "—"}
                      </td>
                      <td className="px-5 py-3.5">
                        <span
                          className={`inline-flex px-2.5 py-0.5 rounded-full text-xs font-medium border ${
                            STATUS_BADGES[org.status] ||
                            "bg-slate-100 text-slate-700 border-slate-200"
                          }`}
                        >
                          {org.status}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 text-right">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setSelectedOrg(org)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
                          >
                            <Eye className="w-3.5 h-3.5" />
                            Details
                          </button>
                          {canActivate && (
                            <button
                              type="button"
                              onClick={() => {
                                setActionError("");
                                setPendingAction({ org, type: "activate" });
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              Activate
                            </button>
                          )}
                          {canSuspend && (
                            <button
                              type="button"
                              onClick={() => {
                                setActionError("");
                                setPendingAction({ org, type: "suspend" });
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-xs font-medium text-white"
                            >
                              <PauseCircle className="w-3.5 h-3.5" />
                              Suspend
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="px-4 sm:px-5 py-3 border-t border-slate-200 flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600">
          <span>
            Total: <strong className="text-slate-900">{total}</strong> · Page {page} of{" "}
            {totalPages}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-50"
            >
              Previous
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || loading}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-50"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {selectedOrg && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="org-details-modal-title"
          className="fixed inset-0 z-40 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-lg max-h-[90dvh] flex flex-col bg-white rounded-xl border border-slate-200 shadow-xl overflow-hidden">
            <div className="px-5 sm:px-6 py-4 border-b border-slate-200 flex items-center justify-between shrink-0">
              <div className="flex items-center gap-2 min-w-0">
                <Building2 className="w-4 h-4 text-brand-aqua shrink-0" />
                <h2
                  id="org-details-modal-title"
                  className="text-base font-semibold text-slate-900 truncate"
                >
                  Organization Details
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setSelectedOrg(null)}
                aria-label="Close organization details"
                className="text-slate-400 hover:text-slate-600 p-1 shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <dl className="p-5 sm:p-6 grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm overflow-y-auto flex-1">
              <DetailItem label="Name" value={selectedOrg.name} />
              <DetailItem label="Slug" value={selectedOrg.slug} />
              <DetailItem label="Status" value={selectedOrg.status} />
              <DetailItem label="Active Flag" value={selectedOrg.is_active ? "True" : "False"} />
              <DetailItem label="Company Email" value={selectedOrg.company_email || "—"} />
              <DetailItem label="Company Phone" value={selectedOrg.company_phone || "—"} />
              <DetailItem label="Website" value={selectedOrg.website || "—"} />
              <DetailItem
                label="Registration Mode"
                value={selectedOrg.registration_mode || "—"}
              />
              <div className="sm:col-span-2">
                <DetailItem label="Organization ID" value={selectedOrg.id} mono />
              </div>
            </dl>
            <div className="px-5 sm:px-6 py-4 bg-slate-50 border-t border-slate-200 flex flex-wrap justify-end gap-2 shrink-0">
              {(selectedOrg.status === "pending_verification" ||
                selectedOrg.status === "suspended") && (
                <button
                  type="button"
                  onClick={() => {
                    setActionError("");
                    setPendingAction({ org: selectedOrg, type: "activate" });
                  }}
                  className="px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs font-medium text-white"
                >
                  Activate Organization
                </button>
              )}
              {selectedOrg.status === "active" && (
                <button
                  type="button"
                  onClick={() => {
                    setActionError("");
                    setPendingAction({ org: selectedOrg, type: "suspend" });
                  }}
                  className="px-3.5 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-xs font-medium text-white"
                >
                  Suspend Organization
                </button>
              )}
              <button
                type="button"
                onClick={() => setSelectedOrg(null)}
                className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {pendingAction && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="org-action-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl p-5 sm:p-6 space-y-4">
            <h2
              id="org-action-confirm-title"
              className="text-base font-semibold text-slate-900"
            >
              {pendingAction.type === "activate"
                ? "Confirm Organization Activation"
                : "Confirm Organization Suspension"}
            </h2>
            <p className="text-sm text-slate-600">
              {pendingAction.type === "activate"
                ? `Activate "${pendingAction.org.name}"? Normal tenant workflows and member access will be enabled.`
                : `Suspend "${pendingAction.org.name}"? Tenant members will immediately lose access to normal organization operations.`}
            </p>
            {actionError && (
              <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg p-2.5">
                {actionError}
              </p>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  setActionError("");
                  setPendingAction(null);
                }}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={confirmAction}
                className={`px-4 py-2 rounded-lg text-xs font-medium text-white disabled:opacity-50 ${
                  pendingAction.type === "activate"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : "bg-rose-600 hover:bg-rose-700"
                }`}
              >
                {submitting
                  ? "Processing..."
                  : pendingAction.type === "activate"
                    ? "Confirm Activate"
                    : "Confirm Suspend"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function DetailItem({ label, value, mono = false }) {
  return (
    <div>
      <dt className="text-xs font-medium text-slate-500">{label}</dt>
      <dd
        className={`mt-0.5 text-slate-900 break-all ${
          mono ? "font-mono text-xs" : ""
        }`}
      >
        {value}
      </dd>
    </div>
  );
}

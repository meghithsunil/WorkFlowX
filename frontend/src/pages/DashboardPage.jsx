import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  Building2,
  CheckSquare,
  Clock,
  FileText,
  GitBranch,
  Layers,
  Shield,
  Timer,
  Users,
} from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import {
  DailyTrendChart,
  DateRangeSelector,
  HorizontalBarChart,
  StatusDistributionChart,
} from "../components/analytics/AnalyticsCharts";
import Alert from "../components/ui/Alert";
import Badge from "../components/ui/Badge";
import { Card, CardHeader } from "../components/ui/Card";
import EmptyState from "../components/ui/EmptyState";
import { useAuth } from "../context/AuthContext";

const STATUS_BADGE_VARIANT = {
  DRAFT: "neutral",
  SUBMITTED: "info",
  APPROVED: "success",
  REJECTED: "danger",
  WITHDRAWN: "warning",
  CANCELLED: "neutral",
};

const REQUEST_STATUS_CONFIG = [
  { key: "DRAFT", label: "Draft", barClass: "bg-ink-muted/60" },
  { key: "SUBMITTED", label: "Submitted", barClass: "bg-brand-aqua" },
  { key: "APPROVED", label: "Approved", barClass: "bg-emerald-600" },
  { key: "REJECTED", label: "Rejected", barClass: "bg-rose-600" },
  { key: "WITHDRAWN", label: "Withdrawn", barClass: "bg-amber-500" },
  { key: "CANCELLED", label: "Cancelled", barClass: "bg-brand-ocean/70" },
];

const SCOPE_LABELS = {
  organization: "Organization-wide scope",
  department: "Assigned department scope",
  self: "Personal requests only",
};

function formatHours(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  const num = Number(value);
  if (num < 1) {
    return `${Math.round(num * 60)}m`;
  }
  return `${num.toFixed(1)}h`;
}

export default function DashboardPage() {
  const {
    activeOrgId,
    activeOrganization,
    unreadCount,
    isOwner,
    orgPermissions,
    canApprove,
    accessLevel,
  } = useAuth();

  const [days, setDays] = useState(30);
  const [analytics, setAnalytics] = useState(null);
  const [recentRequests, setRecentRequests] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const isActiveOrg = Boolean(
    activeOrgId && activeOrganization?.status === "active"
  );
  const showApprovals = Boolean(canApprove || isOwner);

  useEffect(() => {
    if (!isActiveOrg) {
      setLoading(false);
      setError("");
      setAnalytics(null);
      setRecentRequests([]);
      return;
    }

    let cancelled = false;
    async function load() {
      setLoading(true);
      setError("");
      try {
        const [analyticsRes, reqRes] = await Promise.all([
          apiClient.get("/organization/analytics/summary", {
            params: { days },
          }),
          apiClient.get("/organization/requests", {
            params: { page: 1, page_size: 5 },
          }),
        ]);
        if (cancelled) return;
        setAnalytics(analyticsRes.data || null);
        setRecentRequests(
          Array.isArray(reqRes.data?.items) ? reqRes.data.items : []
        );
      } catch (err) {
        if (!cancelled) {
          setAnalytics(null);
          setError(extractApiError(err, "Unable to load dashboard analytics."));
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [activeOrgId, isActiveOrg, days]);

  if (!activeOrgId) {
    return (
      <Card className="p-6">
        <h2 className="text-lg font-semibold text-ink">
          No Organization Selected
        </h2>
        <p className="text-sm text-ink-muted mt-1">
          Create or join an organization to start submitting requests and managing
          approvals.
        </p>
        <Link
          to="/organization"
          className="inline-flex items-center gap-2 mt-4 px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-sm font-medium transition-colors"
        >
          Go to Organization Setup
          <ArrowRight className="w-4 h-4" />
        </Link>
      </Card>
    );
  }

  if (!isActiveOrg) {
    const isPending = activeOrganization?.status === "pending_verification";
    return (
      <div className="space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink">
            Dashboard
          </h1>
          <p className="text-sm text-ink-muted">
            {activeOrganization?.name} &middot; Status:{" "}
            <span className="font-medium text-ink">
              {activeOrganization?.status}
            </span>
          </p>
        </div>

        <Alert
          variant={isPending ? "warning" : "error"}
          title={
            isPending
              ? "Organization Pending Verification"
              : "Organization Suspended"
          }
        >
          <p>
            {isPending
              ? "Your organization is awaiting platform administrator verification. Requests, approvals, and configuration tools will become available once activated."
              : "This organization is currently suspended. Contact a platform administrator to restore access."}
          </p>
          <Link
            to="/organization"
            className="inline-flex items-center gap-2 mt-3 px-3.5 py-2 rounded-lg bg-white border border-surface-line text-ink text-xs font-medium hover:bg-surface-subtle transition-colors"
          >
            View Organization Details
            <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </Alert>
      </div>
    );
  }

  const subtitle =
    accessLevel === "org_owner"
      ? "Organization-wide operational overview"
      : accessLevel === "org_admin"
        ? "Administration overview scoped to your permissions"
        : "Your requests, notifications, and assigned approvals";

  const orgCounts = analytics?.org_counts || {};
  const approvalSummary = analytics?.approval_summary || null;
  const statusItems = REQUEST_STATUS_CONFIG.map((cfg) => ({
    ...cfg,
    value: analytics?.requests_by_status?.[cfg.key] ?? 0,
  }));

  const showResourceCards =
    (accessLevel === "org_owner" || accessLevel === "org_admin") &&
    [
      orgCounts.members,
      orgCounts.active_departments,
      orgCounts.roles,
      orgCounts.workflows,
      orgCounts.templates,
    ].some((val) => val !== null && val !== undefined);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold tracking-tight text-ink">
            {accessLevel === "org_owner"
              ? "Organization Owner Dashboard"
              : accessLevel === "org_admin"
                ? "Organization Admin Dashboard"
                : "Employee Dashboard"}
          </h1>
          <div className="flex flex-wrap items-center gap-2 mt-1">
            <p className="text-sm text-ink-muted">
              {activeOrganization?.name} &middot; {subtitle}
            </p>
            {analytics?.scope && (
              <Badge variant="brand" dot>
                {SCOPE_LABELS[analytics.scope] || analytics.scope}
              </Badge>
            )}
          </div>
        </div>

        <DateRangeSelector
          value={days}
          onChange={setDays}
          disabled={loading}
        />
      </div>

      {error && <Alert variant="warning">{error}</Alert>}

      {loading ? (
        <div className="space-y-6" aria-busy="true" aria-label="Loading dashboard">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {[0, 1, 2, 3].map((i) => (
              <Card key={i} className="p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="wfx-skeleton h-4 w-24" />
                  <div className="wfx-skeleton h-8 w-8" />
                </div>
                <div className="wfx-skeleton h-8 w-16" />
              </Card>
            ))}
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="p-5 space-y-3">
              <div className="wfx-skeleton h-4 w-40" />
              <div className="wfx-skeleton h-32 w-full" />
            </Card>
            <Card className="p-5 space-y-3">
              <div className="wfx-skeleton h-4 w-40" />
              <div className="wfx-skeleton h-32 w-full" />
            </Card>
          </div>
        </div>
      ) : (
        <>
          <div className="wfx-stagger grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <StatCard
              to="/requests"
              title={
                analytics?.scope === "self" ? "My Requests" : "Visible Requests"
              }
              value={analytics?.total_requests ?? 0}
              icon={FileText}
              tone="bg-brand-aqua-soft text-brand-ocean"
            />
            {(showApprovals || approvalSummary !== null) && (
              <StatCard
                to={showApprovals ? "/approvals" : "/requests"}
                title="Pending Approvals"
                value={approvalSummary?.pending ?? 0}
                icon={CheckSquare}
                tone="bg-emerald-50 text-emerald-700"
              />
            )}
            <StatCard
              to="/notifications"
              title="Unread Notifications"
              value={unreadCount}
              icon={Bell}
              tone="bg-brand-aqua-tint text-brand-aqua-hover"
            />
            <Card className="p-5 min-w-0">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium text-ink-muted">
                  Avg Resolution Time
                </span>
                <div className="p-2 rounded-lg bg-surface-subtle text-brand-ocean shrink-0">
                  <Timer className="w-4 h-4" />
                </div>
              </div>
              <p className="text-3xl font-semibold text-ink mt-2 tabular-nums">
                {formatHours(analytics?.avg_resolution_hours)}
              </p>
              {approvalSummary !== null && (
                <p className="text-xs text-ink-muted mt-1 tabular-nums">
                  Approval turnaround:{" "}
                  <strong className="text-ink">
                    {formatHours(analytics?.avg_approval_turnaround_hours)}
                  </strong>
                </p>
              )}
            </Card>
          </div>

          {showResourceCards && (
            <div className="wfx-stagger grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
              {orgCounts.members !== null && orgCounts.members !== undefined && (
                <StatCard
                  to="/employees-access"
                  title="Members"
                  value={orgCounts.members}
                  icon={Users}
                  tone="bg-brand-aqua-tint text-brand-aqua-hover"
                />
              )}
              {orgCounts.active_departments !== null &&
                orgCounts.active_departments !== undefined && (
                  <StatCard
                    to={
                      orgPermissions?.manageDepartments
                        ? "/employees-access"
                        : "/organization"
                    }
                    title="Active Departments"
                    value={orgCounts.active_departments}
                    icon={Building2}
                    tone="bg-brand-aqua-tint text-brand-aqua-hover"
                  />
                )}
              {orgCounts.roles !== null && orgCounts.roles !== undefined && (
                <StatCard
                  to="/employees-access"
                  title="Roles"
                  value={orgCounts.roles}
                  icon={Shield}
                  tone="bg-brand-aqua-tint text-brand-aqua-hover"
                />
              )}
              {orgCounts.workflows !== null &&
                orgCounts.workflows !== undefined && (
                  <StatCard
                    to="/request-configuration"
                    title="Workflows"
                    value={orgCounts.workflows}
                    icon={GitBranch}
                    tone="bg-brand-aqua-tint text-brand-aqua-hover"
                  />
                )}
              {orgCounts.templates !== null &&
                orgCounts.templates !== undefined && (
                  <StatCard
                    to="/request-configuration"
                    title="Templates"
                    value={orgCounts.templates}
                    icon={Layers}
                    tone="bg-brand-aqua-tint text-brand-aqua-hover"
                  />
                )}
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <StatusDistributionChart
              title={
                analytics?.scope === "self"
                  ? "My Requests by Status"
                  : "Requests by Status"
              }
              items={statusItems}
              emptyMessage="No requests found in your authorized scope."
            />
            <DailyTrendChart
              title={`Daily Request Submissions (${days}d)`}
              data={analytics?.daily_request_trend || []}
              emptyMessage={`No requests created in the last ${days} days.`}
            />
          </div>

          {approvalSummary !== null && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <StatusDistributionChart
                title="Approval Task Performance"
                items={[
                  {
                    key: "PENDING",
                    label: "Pending",
                    value: approvalSummary.pending,
                    barClass: "bg-brand-aqua",
                  },
                  {
                    key: "APPROVED",
                    label: "Approved",
                    value: approvalSummary.approved,
                    barClass: "bg-emerald-600",
                  },
                  {
                    key: "REJECTED",
                    label: "Rejected",
                    value: approvalSummary.rejected,
                    barClass: "bg-rose-600",
                  },
                  {
                    key: "CANCELLED",
                    label: "Cancelled",
                    value: approvalSummary.cancelled,
                    barClass: "bg-brand-ocean/70",
                  },
                ]}
                emptyMessage="No approval tasks in your scope yet."
              />

              {(analytics?.scope === "organization" ||
                analytics?.scope === "department") && (
                <HorizontalBarChart
                  title="Requests by Department"
                  subtitle={
                    analytics.scope === "department"
                      ? "Assigned departments only"
                      : "All departments"
                  }
                  items={analytics?.department_breakdown || []}
                  emptyMessage="No department request data available yet."
                />
              )}
            </div>
          )}

          {approvalSummary === null &&
            (analytics?.scope === "organization" ||
              analytics?.scope === "department") && (
              <HorizontalBarChart
                title="Requests by Department"
                subtitle={
                  analytics.scope === "department"
                    ? "Assigned departments only"
                    : "All departments"
                }
                items={analytics?.department_breakdown || []}
                emptyMessage="No department request data available yet."
              />
            )}

          <Card className="overflow-hidden">
            <CardHeader>
              <h2 className="text-base font-semibold text-ink">
                Recent Requests
              </h2>
              <Link
                to="/requests"
                className="text-sm text-brand-aqua hover:text-brand-aqua-hover hover:underline font-medium shrink-0"
              >
                View all
              </Link>
            </CardHeader>
            {recentRequests.length === 0 ? (
              <EmptyState
                icon={FileText}
                title="No recent requests"
                description="Requests submitted in this organization will appear here."
              />
            ) : (
              <ul className="divide-y divide-surface-line">
                {recentRequests.map((req) => (
                  <li
                    key={req.id}
                    className="px-4 sm:px-5 py-3.5 flex flex-wrap items-center justify-between gap-2 hover:bg-brand-aqua-tint/50 transition-colors"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-ink break-words">
                        {req.title}
                      </p>
                      <p className="text-xs text-ink-muted break-all font-mono">
                        {req.id}
                      </p>
                    </div>
                    <Badge
                      variant={STATUS_BADGE_VARIANT[req.status] || "neutral"}
                      dot
                    >
                      {req.status}
                    </Badge>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

function StatCard({ to, title, value, icon: Icon, tone }) {
  return (
    <Link
      to={to}
      className="wfx-card-interactive bg-surface-card rounded-xl border border-surface-line shadow-card p-5 min-w-0 block"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium text-ink-muted">{title}</span>
        <div className={`p-2 rounded-lg shrink-0 ${tone}`}>
          <Icon className="w-4 h-4" />
        </div>
      </div>
      <p className="text-3xl font-semibold text-ink mt-2 tabular-nums">
        {value}
      </p>
    </Link>
  );
}

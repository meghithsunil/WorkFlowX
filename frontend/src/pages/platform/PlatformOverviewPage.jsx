import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  Building2,
  CheckCircle2,
  ClipboardList,
  Clock,
  PauseCircle,
  RefreshCw,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";
import {
  DailyTrendChart,
  DateRangeSelector,
  StatusDistributionChart,
} from "../../components/analytics/AnalyticsCharts";
import Alert from "../../components/ui/Alert";
import Badge from "../../components/ui/Badge";
import Button from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import EmptyState from "../../components/ui/EmptyState";

const STATUS_BADGE_VARIANT = {
  pending_verification: "warning",
  active: "success",
  suspended: "danger",
};

export default function PlatformOverviewPage() {
  const [days, setDays] = useState(30);
  const [refreshTick, setRefreshTick] = useState(0);
  const [analytics, setAnalytics] = useState(null);
  const [recentOrgs, setRecentOrgs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function loadOverview() {
      setLoading(true);
      setError("");
      try {
        const [analyticsRes, recentRes] = await Promise.all([
          apiClient.get("/platform/analytics/summary", { params: { days } }),
          apiClient.get("/platform/organizations", {
            params: { page: 1, page_size: 5 },
          }),
        ]);
        if (cancelled) return;
        setAnalytics(analyticsRes.data || null);
        setRecentOrgs(
          Array.isArray(recentRes.data?.items) ? recentRes.data.items : []
        );
      } catch (err) {
        if (!cancelled) {
          setAnalytics(null);
          setError(extractApiError(err, "Failed to load platform analytics."));
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    loadOverview();
    return () => {
      cancelled = true;
    };
  }, [days, refreshTick]);

  const orgsByStatus = analytics?.organizations_by_status || {};
  const appsByStatus = analytics?.applications_by_status || {};
  const auditEvents = Array.isArray(analytics?.recent_audit_events)
    ? analytics.recent_audit_events
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink">
            Platform Overview
          </h1>
          <p className="text-sm text-ink-muted mt-1">
            Monitor tenant organizations, onboarding applications, and platform
            audit activity.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DateRangeSelector
            value={days}
            onChange={setDays}
            disabled={loading}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={loading}
            onClick={() => setRefreshTick((t) => t + 1)}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </div>

      {error && <Alert variant="error">{error}</Alert>}

      {loading ? (
        <div className="space-y-6" aria-busy="true" aria-label="Loading platform analytics">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
            {[0, 1, 2, 3, 4].map((i) => (
              <Card key={i} className="p-4 space-y-2.5">
                <div className="wfx-skeleton h-3.5 w-24" />
                <div className="wfx-skeleton h-7 w-14" />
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
          <div className="wfx-stagger grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
            <SummaryCard
              title="Total Organizations"
              value={analytics?.total_organizations ?? 0}
              icon={Building2}
              tone="bg-brand-aqua-soft text-brand-ocean"
            />
            <SummaryCard
              title="Pending Verification"
              value={orgsByStatus.pending_verification ?? 0}
              icon={Clock}
              tone="bg-amber-50 text-amber-700"
            />
            <SummaryCard
              title="Active"
              value={orgsByStatus.active ?? 0}
              icon={CheckCircle2}
              tone="bg-emerald-50 text-emerald-700"
            />
            <SummaryCard
              title="Suspended"
              value={orgsByStatus.suspended ?? 0}
              icon={PauseCircle}
              tone="bg-rose-50 text-rose-700"
            />
            <SummaryCard
              title="Pending Applications"
              value={appsByStatus.PENDING ?? 0}
              icon={ClipboardList}
              tone="bg-brand-aqua-tint text-brand-aqua-hover"
            />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <StatusDistributionChart
              title="Organizations by Status"
              items={[
                {
                  key: "active",
                  label: "Active",
                  value: orgsByStatus.active ?? 0,
                  barClass: "bg-emerald-600",
                },
                {
                  key: "pending_verification",
                  label: "Pending",
                  value: orgsByStatus.pending_verification ?? 0,
                  barClass: "bg-amber-500",
                },
                {
                  key: "suspended",
                  label: "Suspended",
                  value: orgsByStatus.suspended ?? 0,
                  barClass: "bg-rose-600",
                },
              ]}
              emptyMessage="No organizations registered yet."
            />
            <StatusDistributionChart
              title="Applications by Status"
              items={[
                {
                  key: "PENDING",
                  label: "Pending",
                  value: appsByStatus.PENDING ?? 0,
                  barClass: "bg-amber-500",
                },
                {
                  key: "APPROVED",
                  label: "Approved",
                  value: appsByStatus.APPROVED ?? 0,
                  barClass: "bg-emerald-600",
                },
                {
                  key: "REJECTED",
                  label: "Rejected",
                  value: appsByStatus.REJECTED ?? 0,
                  barClass: "bg-rose-600",
                },
              ]}
              emptyMessage="No organization applications submitted yet."
            />
          </div>

          <DailyTrendChart
            title={`New Organizations Trend (${days}d)`}
            data={analytics?.daily_organization_trend || []}
            color="#203744"
            fillColor="#D5EBEB"
            emptyMessage={`No organizations created in the last ${days} days.`}
          />

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="overflow-hidden min-w-0">
              <CardHeader>
                <h2 className="text-sm font-semibold text-ink">
                  Recent Organizations
                </h2>
                <div className="flex flex-wrap items-center gap-3 sm:gap-4 text-xs font-medium">
                  <Link
                    to="/platform/applications"
                    className="text-ink-muted hover:text-brand-aqua"
                  >
                    Applications ({appsByStatus.PENDING ?? 0})
                  </Link>
                  <Link
                    to="/platform/organizations"
                    className="text-brand-aqua hover:text-brand-aqua-hover"
                  >
                    Manage all →
                  </Link>
                </div>
              </CardHeader>

              {recentOrgs.length === 0 ? (
                <EmptyState
                  icon={Building2}
                  title="No organizations yet"
                  description="Newly registered tenant organizations will appear here."
                />
              ) : (
                <div className="divide-y divide-surface-line">
                  {recentOrgs.map((org) => (
                    <div
                      key={org.id}
                      className="px-4 sm:px-5 py-3.5 flex flex-wrap items-center justify-between gap-2 hover:bg-brand-aqua-tint/50 transition-colors"
                    >
                      <div className="min-w-0">
                        <p className="text-sm font-medium text-ink truncate">
                          {org.name}
                        </p>
                        <p className="text-xs text-ink-muted truncate">
                          {org.company_email || "No company email"} · {org.slug}
                        </p>
                      </div>
                      <Badge
                        variant={STATUS_BADGE_VARIANT[org.status] || "neutral"}
                        dot
                      >
                        {org.status}
                      </Badge>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            <Card className="overflow-hidden min-w-0">
              <CardHeader className="justify-start gap-2">
                <Activity className="w-4 h-4 text-brand-aqua shrink-0" />
                <h2 className="text-sm font-semibold text-ink">
                  Recent Platform Audit Events
                </h2>
              </CardHeader>

              {auditEvents.length === 0 ? (
                <EmptyState
                  icon={Activity}
                  title="No audit events"
                  description="Platform administrative events will appear here as actions occur."
                />
              ) : (
                <div className="divide-y divide-surface-line max-h-96 overflow-y-auto">
                  {auditEvents.map((ev) => {
                    const metaEntries = Object.entries(ev.metadata || {});
                    return (
                      <div
                        key={ev.id}
                        className="px-4 sm:px-5 py-3 space-y-1 hover:bg-surface-canvas/70 transition-colors"
                      >
                        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1">
                          <span className="text-xs font-semibold text-ink break-words">
                            {ev.action}
                          </span>
                          <span className="text-[11px] text-ink-muted shrink-0 tabular-nums">
                            {new Date(ev.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="text-xs text-ink-muted break-all">
                          {ev.entity_type}
                          {ev.entity_id ? ` · ${ev.entity_id}` : ""}
                        </p>
                        {metaEntries.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            {metaEntries.map(([k, v]) => (
                              <span
                                key={k}
                                className="px-2 py-0.5 rounded bg-brand-aqua-tint border border-brand-aqua-border/60 text-brand-ocean font-mono text-[10px] break-all"
                              >
                                {k}={String(v)}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

function SummaryCard({ title, value, icon: Icon, tone }) {
  return (
    <Card className="wfx-card-interactive p-4 flex items-center justify-between gap-2 min-w-0">
      <div className="min-w-0">
        <p className="text-xs font-medium text-ink-muted">{title}</p>
        <p className="text-2xl font-semibold text-ink mt-1 tabular-nums">
          {value}
        </p>
      </div>
      <div className={`p-2.5 rounded-lg shrink-0 ${tone}`}>
        <Icon className="w-5 h-5" />
      </div>
    </Card>
  );
}

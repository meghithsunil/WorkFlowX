import { useCallback, useEffect, useState } from "react";
import { Bell, Check, CheckCheck } from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import EmptyState from "../components/ui/EmptyState";
import Pagination from "../components/ui/Pagination";
import { useAuth } from "../context/AuthContext";

export default function NotificationsPage() {
  const { activeOrgId, refreshUnreadCount } = useAuth();
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [unreadCount, setUnreadCount] = useState(0);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const pageSize = 20;

  const load = useCallback(async () => {
    if (!activeOrgId) return;
    setLoading(true);
    setError("");
    try {
      const res = await apiClient.get("/organization/notifications", {
        params: { unread_only: unreadOnly, page, page_size: pageSize },
      });
      setItems(res.data?.items || []);
      setTotal(res.data?.total ?? 0);
      setUnreadCount(res.data?.unread_count ?? 0);
    } catch (err) {
      setError(extractApiError(err, "Failed to load notifications."));
    } finally {
      setLoading(false);
    }
  }, [activeOrgId, unreadOnly, page]);

  useEffect(() => {
    load();
  }, [load]);

  const markRead = async (id) => {
    setError("");
    try {
      await apiClient.post(`/organization/notifications/${id}/read`);
      await Promise.all([load(), refreshUnreadCount()]);
    } catch (err) {
      setError(extractApiError(err, "Failed to mark notification as read."));
    }
  };

  const markAllRead = async () => {
    setError("");
    try {
      await apiClient.post("/organization/notifications/read-all");
      await Promise.all([load(), refreshUnreadCount()]);
    } catch (err) {
      setError(extractApiError(err, "Failed to mark all as read."));
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">
            Notifications
          </h1>
          <p className="text-sm text-ink-muted tabular-nums">
            {unreadCount} unread of {total} total
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="inline-flex items-center gap-2 text-sm text-ink cursor-pointer">
            <input
              type="checkbox"
              checked={unreadOnly}
              onChange={(e) => {
                setUnreadOnly(e.target.checked);
                setPage(1);
              }}
              className="rounded border-surface-line text-brand-aqua focus:ring-brand-aqua"
            />
            Unread only
          </label>
          <Button
            variant="primary"
            size="sm"
            onClick={markAllRead}
            disabled={unreadCount === 0}
          >
            <CheckCheck className="w-4 h-4" />
            Mark all read
          </Button>
        </div>
      </div>

      {error && <Alert variant="error">{error}</Alert>}

      <Card className="divide-y divide-surface-line overflow-hidden">
        {loading ? (
          <div className="divide-y divide-surface-line" aria-busy="true" aria-label="Loading notifications">
            {[0, 1, 2].map((i) => (
              <div key={i} className="p-4 sm:p-5 flex items-start gap-3">
                <div className="wfx-skeleton h-8 w-8 shrink-0" />
                <div className="flex-1 space-y-2">
                  <div className="wfx-skeleton h-4 w-48" />
                  <div className="wfx-skeleton h-3.5 w-full max-w-md" />
                </div>
              </div>
            ))}
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={Bell}
            title="All caught up"
            description="No notifications to display for the current filter."
          />
        ) : (
          items.map((item) => {
            const isUnread = !item.read_at;
            return (
              <div
                key={item.id}
                className={`p-4 sm:p-5 flex flex-col sm:flex-row sm:items-start justify-between gap-3 sm:gap-4 transition-all duration-200 ${
                  isUnread
                    ? "bg-brand-aqua-tint border-l-4 border-l-brand-aqua"
                    : "bg-surface-card hover:bg-surface-canvas/60"
                }`}
              >
                <div className="flex items-start gap-3 min-w-0">
                  <div
                    className={`p-2 rounded-lg shrink-0 mt-0.5 ${
                      isUnread
                        ? "bg-brand-aqua-soft text-brand-ocean"
                        : "bg-surface-subtle text-ink-muted"
                    }`}
                  >
                    <Bell className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      {isUnread && (
                        <span
                          className="wfx-unread-pulse w-2 h-2 rounded-full bg-brand-aqua shrink-0"
                          aria-hidden="true"
                        />
                      )}
                      <span className="text-sm font-semibold text-ink break-words">
                        {item.title}
                      </span>
                      <Badge variant={isUnread ? "brand" : "neutral"}>
                        {item.event_type}
                      </Badge>
                    </div>
                    <p className="text-sm text-ink/85 mt-1 break-words">
                      {item.message}
                    </p>
                    <p className="text-xs text-ink-muted mt-1 tabular-nums">
                      {new Date(item.created_at).toLocaleString()}
                    </p>
                  </div>
                </div>
                {isUnread && (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => markRead(item.id)}
                    className="shrink-0 self-start"
                  >
                    <Check className="w-3.5 h-3.5" />
                    Mark read
                  </Button>
                )}
              </div>
            );
          })
        )}
      </Card>

      {totalPages > 1 && (
        <Pagination
          page={page}
          totalPages={totalPages}
          total={total}
          onPageChange={setPage}
          disabled={loading}
        />
      )}
    </div>
  );
}

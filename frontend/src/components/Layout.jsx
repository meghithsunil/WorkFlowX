import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  Bell,
  Building2,
  CheckSquare,
  ClipboardList,
  FileText,
  LayoutDashboard,
  LogOut,
  Menu,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";

const platformNavItems = [
  { to: "/platform", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/platform/organizations", label: "Organizations", icon: Building2 },
  {
    to: "/platform/applications",
    label: "Organization Applications",
    icon: ClipboardList,
  },
];

const PORTAL_LABELS = {
  platform_admin: "Platform Admin Console",
  org_owner: "Organization Owner Portal",
  org_admin: "Organization Admin Portal",
  employee: "Employee Workspace",
};

export default function Layout() {
  const {
    user,
    organizations,
    activeOrgId,
    activeOrganization,
    selectOrganization,
    unreadCount,
    isPlatformAdmin,
    isOwner,
    orgPermissions,
    canApprove,
    accessLevel,
    logout,
  } = useAuth();
  const location = useLocation();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => {
    setMobileMenuOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileMenuOpen) return undefined;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [mobileMenuOpen]);

  const isActiveOrg = Boolean(
    activeOrgId && activeOrganization?.status === "active"
  );
  const canConfigureRequests =
    isActiveOrg &&
    Boolean(
      orgPermissions?.manageRequestTypes ||
        orgPermissions?.manageRequestTemplates
    );
  const canManageAccess =
    isActiveOrg &&
    Boolean(
      isOwner ||
        orgPermissions?.manageMembers ||
        orgPermissions?.manageDepartments ||
        orgPermissions?.manageRoles
    );
  const showApprovals = isActiveOrg && Boolean(canApprove || isOwner);

  let activeNavItems = platformNavItems;
  if (!isPlatformAdmin) {
    if (accessLevel === "org_owner" || accessLevel === "org_admin") {
      activeNavItems = [
        { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
        { to: "/requests", label: "Requests", icon: FileText },
        ...(showApprovals
          ? [{ to: "/approvals", label: "Approvals", icon: CheckSquare }]
          : []),
        ...(canConfigureRequests
          ? [
              {
                to: "/request-configuration",
                label: "Request Configuration",
                icon: SlidersHorizontal,
              },
            ]
          : []),
        ...(canManageAccess
          ? [
              {
                to: "/employees-access",
                label: "Employees & Access",
                icon: Users,
              },
            ]
          : []),
        { to: "/notifications", label: "Notifications", icon: Bell },
        {
          to: "/organization",
          label: "Organization Settings",
          icon: Building2,
        },
      ];
    } else {
      activeNavItems = [
        { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
        { to: "/requests", label: "My Requests", icon: FileText },
        ...(showApprovals
          ? [{ to: "/approvals", label: "Approvals", icon: CheckSquare }]
          : []),
        { to: "/notifications", label: "Notifications", icon: Bell },
        { to: "/organization", label: "Organization", icon: Building2 },
      ];
    }
  }

  const renderSidebarContent = (isDrawer = false) => (
    <>
      <div className="px-6 py-5 border-b border-brand-ocean-border flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className="w-2.5 h-2.5 rounded-full bg-brand-aqua shrink-0"
              aria-hidden="true"
            />
            <span className="text-xl font-semibold tracking-tight text-white">
              WorkFlowX
            </span>
          </div>
          <p className="text-xs text-white/65 mt-1 truncate">
            {PORTAL_LABELS[accessLevel] || "Employee Workspace"}
          </p>
        </div>
        {isDrawer && (
          <button
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            aria-label="Close navigation menu"
            className="p-2 rounded-lg text-white/70 hover:bg-brand-ocean-hover hover:text-white transition-colors shrink-0"
          >
            <X className="w-5 h-5" />
          </button>
        )}
      </div>

      <nav
        aria-label={isDrawer ? "Mobile navigation" : "Main navigation"}
        className="flex-1 px-3 py-4 space-y-1 overflow-y-auto"
      >
        {activeNavItems.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={() => setMobileMenuOpen(false)}
            className={({ isActive }) =>
              `flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors border-l-2 ${
                isActive
                  ? "bg-brand-aqua text-white border-brand-aqua-soft shadow-sm"
                  : "text-white/75 border-transparent hover:bg-brand-ocean-hover hover:text-white"
              }`
            }
          >
            <span className="flex items-center gap-3 min-w-0">
              <Icon className="w-4 h-4 shrink-0" />
              <span className="truncate">{label}</span>
            </span>
            {!isPlatformAdmin && to === "/notifications" && unreadCount > 0 && (
              <span className="px-2 py-0.5 text-xs font-semibold rounded-full bg-brand-aqua-soft text-brand-ocean shrink-0 tabular-nums">
                {unreadCount}
              </span>
            )}
          </NavLink>
        ))}
      </nav>

      <div className="p-4 border-t border-brand-ocean-border">
        <div className="text-xs font-medium text-white truncate">
          {user?.display_name || user?.name}
        </div>
        <div className="text-xs text-white/60 truncate mb-3">{user?.email}</div>
        <button
          type="button"
          onClick={() => {
            setMobileMenuOpen(false);
            logout();
          }}
          className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-medium bg-brand-ocean-hover hover:bg-brand-ocean-border text-white/90 border border-brand-ocean-border transition-colors"
        >
          <LogOut className="w-3.5 h-3.5" />
          Sign out
        </button>
      </div>
    </>
  );

  return (
    <div className="min-h-screen flex bg-surface-canvas overflow-x-hidden">
      <aside className="hidden lg:flex lg:w-64 lg:shrink-0 bg-brand-ocean text-white flex-col">
        {renderSidebarContent(false)}
      </aside>

      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <button
            type="button"
            aria-label="Close navigation menu"
            onClick={() => setMobileMenuOpen(false)}
            className="fixed inset-0 bg-brand-ocean/60 cursor-default"
          />
          <aside
            id="mobile-navigation-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Navigation menu"
            className="relative z-10 w-64 max-w-[85vw] bg-brand-ocean text-white flex flex-col shadow-xl"
          >
            {renderSidebarContent(true)}
          </aside>
        </div>
      )}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-16 bg-surface-card border-b border-surface-line px-4 sm:px-6 flex items-center justify-between gap-2 sm:gap-3">
          <div className="flex items-center gap-2 sm:gap-3 min-w-0 flex-1">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileMenuOpen}
              aria-controls="mobile-navigation-drawer"
              className="lg:hidden p-2 -ml-1 rounded-lg text-ink hover:bg-surface-subtle transition-colors shrink-0"
            >
              <Menu className="w-5 h-5" />
            </button>

            {isPlatformAdmin ? (
              <div className="flex items-center gap-2 text-ink min-w-0">
                <span className="p-1.5 rounded-lg bg-brand-aqua-soft text-brand-ocean shrink-0">
                  <ShieldCheck className="w-4 h-4" />
                </span>
                <span className="text-sm font-semibold truncate">
                  Platform Administration
                </span>
              </div>
            ) : (
              <div className="flex items-center gap-2 sm:gap-3 min-w-0 flex-1">
                <Building2 className="w-4 h-4 text-brand-aqua shrink-0" />
                <label
                  htmlFor="org-select"
                  className="hidden sm:inline text-sm font-medium text-ink-muted shrink-0"
                >
                  Organization:
                </label>
                <select
                  id="org-select"
                  value={activeOrgId}
                  onChange={(e) => selectOrganization(e.target.value)}
                  className="min-w-0 w-full max-w-[200px] sm:max-w-xs truncate text-sm border border-surface-line rounded-lg px-2.5 sm:px-3 py-1.5 bg-white text-ink focus:border-brand-aqua focus:outline-none focus:ring-2 focus:ring-brand-aqua/25"
                >
                  {organizations.length === 0 ? (
                    <option value="">No organizations</option>
                  ) : (
                    organizations.map((org) => (
                      <option key={org.id} value={org.id}>
                        {org.name} ({org.status})
                      </option>
                    ))
                  )}
                </select>
              </div>
            )}
          </div>

          {!isPlatformAdmin && (
            <NavLink
              to="/notifications"
              className="relative p-2 rounded-lg text-ink-muted hover:text-ink hover:bg-surface-subtle transition-colors shrink-0"
              title="Notifications"
              aria-label="Notifications"
            >
              <Bell className="w-5 h-5" />
              {unreadCount > 0 && (
                <span className="absolute -top-0.5 -right-0.5 min-w-[18px] h-[18px] px-1 flex items-center justify-center text-[10px] font-bold rounded-full bg-brand-aqua text-white border border-white tabular-nums">
                  {unreadCount}
                </span>
              )}
            </NavLink>
          )}
        </header>

        <main className="flex-1 min-w-0 p-4 sm:p-6 overflow-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

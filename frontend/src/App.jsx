import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import ErrorBoundary from "./components/ErrorBoundary";
import Layout from "./components/Layout";
import Alert from "./components/ui/Alert";
import Button from "./components/ui/Button";
import { Card } from "./components/ui/Card";
import { AuthProvider, useAuth } from "./context/AuthContext";
import AdminLoginPage from "./pages/AdminLoginPage";
import ApprovalsPage from "./pages/ApprovalsPage";
import DashboardPage from "./pages/DashboardPage";
import LoginPage from "./pages/LoginPage";
import NotificationsPage from "./pages/NotificationsPage";
import OrganizationPage from "./pages/OrganizationPage";
import PlatformApplicationsPage from "./pages/platform/PlatformApplicationsPage";
import PlatformOrganizationsPage from "./pages/platform/PlatformOrganizationsPage";
import PlatformOverviewPage from "./pages/platform/PlatformOverviewPage";
import RegisterPage from "./pages/RegisterPage";
import RequestConfigurationPage from "./pages/RequestConfigurationPage";
import RequestsPage from "./pages/RequestsPage";
import SuperAdminLoginPage from "./pages/SuperAdminLoginPage";

function ProtectedRoute({ children }) {
  const { isAuthenticated, loading, sessionError, reloadSession, logout } = useAuth();
  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-surface-canvas text-sm text-ink-muted">
        Loading session...
      </div>
    );
  }
  if (sessionError) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-surface-canvas px-4">
        <Card className="w-full max-w-md p-6 space-y-4">
          <h2 className="text-base font-semibold text-ink">
            Session Verification Error
          </h2>
          <Alert variant="error">{sessionError}</Alert>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" size="sm" onClick={() => reloadSession()}>
              Retry
            </Button>
            <Button variant="secondary" size="sm" onClick={logout}>
              Sign out
            </Button>
          </div>
        </Card>
      </div>
    );
  }
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }
  return children;
}

function PlatformAdminRoute({ children }) {
  const { isPlatformAdmin } = useAuth();
  if (!isPlatformAdmin) {
    return <Navigate to="/" replace />;
  }
  return children;
}

function NormalUserRoute({ children }) {
  const { isPlatformAdmin } = useAuth();
  if (isPlatformAdmin) {
    return <Navigate to="/platform" replace />;
  }
  return children;
}

function PermissionRoute({ check, redirectTo = "/", children }) {
  const auth = useAuth();
  if (!check(auth)) {
    return <Navigate to={redirectTo} replace />;
  }
  return children;
}

function LegacyWorkflowsRedirect() {
  const { activeOrgId, activeOrganization, orgPermissions } = useAuth();
  const canConfigure =
    Boolean(activeOrgId) &&
    activeOrganization?.status === "active" &&
    Boolean(
      orgPermissions?.manageRequestTypes ||
        orgPermissions?.manageRequestTemplates
    );
  return <Navigate to={canConfigure ? "/request-configuration" : "/"} replace />;
}

export default function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
          <Route path="/admin/login" element={<AdminLoginPage />} />
          <Route path="/super-admin/login" element={<SuperAdminLoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route
            path="/"
            element={
              <ProtectedRoute>
                <Layout />
              </ProtectedRoute>
            }
          >
            <Route
              index
              element={
                <NormalUserRoute>
                  <DashboardPage />
                </NormalUserRoute>
              }
            />
            <Route
              path="requests"
              element={
                <NormalUserRoute>
                  <RequestsPage />
                </NormalUserRoute>
              }
            />
            <Route
              path="approvals"
              element={
                <NormalUserRoute>
                  <PermissionRoute
                    check={(auth) =>
                      Boolean(
                        auth.activeOrgId &&
                          auth.activeOrganization?.status === "active" &&
                          (auth.canApprove || auth.isOwner)
                      )
                    }
                  >
                    <ApprovalsPage />
                  </PermissionRoute>
                </NormalUserRoute>
              }
            />
            <Route
              path="workflows"
              element={
                <NormalUserRoute>
                  <LegacyWorkflowsRedirect />
                </NormalUserRoute>
              }
            />
            <Route
              path="notifications"
              element={
                <NormalUserRoute>
                  <NotificationsPage />
                </NormalUserRoute>
              }
            />
            <Route
              path="organization"
              element={
                <NormalUserRoute>
                  <OrganizationPage />
                </NormalUserRoute>
              }
            />
            <Route
              path="employees-access"
              element={
                <NormalUserRoute>
                  <PermissionRoute
                    check={(auth) =>
                      Boolean(
                        auth.activeOrgId &&
                          auth.activeOrganization?.status === "active" &&
                          (auth.isOwner ||
                            auth.orgPermissions?.manageMembers ||
                            auth.orgPermissions?.manageDepartments ||
                            auth.orgPermissions?.manageRoles)
                      )
                    }
                  >
                    <OrganizationPage />
                  </PermissionRoute>
                </NormalUserRoute>
              }
            />
            <Route
              path="request-configuration"
              element={
                <NormalUserRoute>
                  <PermissionRoute
                    check={(auth) =>
                      Boolean(
                        auth.activeOrgId &&
                          auth.activeOrganization?.status === "active" &&
                          (auth.orgPermissions?.manageRequestTypes ||
                            auth.orgPermissions?.manageRequestTemplates)
                      )
                    }
                  >
                    <RequestConfigurationPage />
                  </PermissionRoute>
                </NormalUserRoute>
              }
            />
            <Route
              path="platform"
              element={
                <PlatformAdminRoute>
                  <PlatformOverviewPage />
                </PlatformAdminRoute>
              }
            />
            <Route
              path="platform/organizations"
              element={
                <PlatformAdminRoute>
                  <PlatformOrganizationsPage />
                </PlatformAdminRoute>
              }
            />
            <Route
              path="platform/applications"
              element={
                <PlatformAdminRoute>
                  <PlatformApplicationsPage />
                </PlatformAdminRoute>
              }
            />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ErrorBoundary>
  );
}

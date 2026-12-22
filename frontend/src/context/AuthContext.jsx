import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import apiClient, {
  extractApiError,
  getStoredOrganizationId,
  getStoredToken,
  setStoredOrganizationId,
  setStoredToken,
} from "../api/client";

const AuthContext = createContext(null);

const EMPTY_ORG_PERMISSIONS = {
  list: [],
  readOrganization: false,
  manageOrganization: false,
  manageMembers: false,
  manageRoles: false,
  manageDepartments: false,
  manageRequestTypes: false,
  manageRequestTemplates: false,
  cancelRequests: false,
  approveDepartment: false,
  approveFinance: false,
};

function buildOrgPermissions(codes) {
  const set = new Set(Array.isArray(codes) ? codes : []);
  return {
    list: Array.from(set),
    readOrganization: set.has("organization.read"),
    manageOrganization: set.has("organization.manage"),
    manageMembers: set.has("organization.members.manage"),
    manageRoles: set.has("organization.roles.manage"),
    manageDepartments: set.has("organization.departments.manage"),
    manageRequestTypes: set.has("request_types.manage"),
    manageRequestTemplates: set.has("request_templates.manage"),
    cancelRequests: set.has("requests.cancel"),
    approveDepartment: set.has("approvals.approve.department"),
    approveFinance: set.has("approvals.approve.finance"),
  };
}

function hasManagementPermission(perms) {
  return Boolean(
    perms.manageOrganization ||
      perms.manageMembers ||
      perms.manageRoles ||
      perms.manageDepartments ||
      perms.manageRequestTypes ||
      perms.manageRequestTemplates ||
      perms.cancelRequests
  );
}

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => getStoredToken());
  const [user, setUser] = useState(null);
  const [organizations, setOrganizations] = useState([]);
  const [activeOrgId, setActiveOrgId] = useState(() => getStoredOrganizationId());
  const [unreadCount, setUnreadCount] = useState(0);
  const [isPlatformAdmin, setIsPlatformAdmin] = useState(false);
  const [isOwner, setIsOwner] = useState(false);
  const [orgPermissions, setOrgPermissions] = useState(EMPTY_ORG_PERMISSIONS);
  const [sessionError, setSessionError] = useState("");
  const [loading, setLoading] = useState(Boolean(getStoredToken()));
  const orgSwitchSeqRef = useRef(0);

  const clearOrgAccess = useCallback(() => {
    setIsOwner(false);
    setOrgPermissions(EMPTY_ORG_PERMISSIONS);
  }, []);

  const logout = useCallback(() => {
    orgSwitchSeqRef.current += 1;
    setStoredToken("");
    setStoredOrganizationId("");
    setToken("");
    setUser(null);
    setOrganizations([]);
    setActiveOrgId("");
    setUnreadCount(0);
    setIsPlatformAdmin(false);
    clearOrgAccess();
    setSessionError("");
  }, [clearOrgAccess]);

  const refreshUnreadCount = useCallback(async (orgIdOverride) => {
    const targetOrg = orgIdOverride ?? getStoredOrganizationId();
    if (!getStoredToken() || !targetOrg) {
      setUnreadCount(0);
      return;
    }
    try {
      const res = await apiClient.get("/organization/notifications/unread-count", {
        headers: { "X-Organization-ID": targetOrg },
      });
      setUnreadCount(res.data?.unread_count ?? 0);
    } catch {
      setUnreadCount(0);
    }
  }, []);

  const resolveOrgAccessContext = useCallback(
    async (orgList, targetOrgId) => {
      const seq = ++orgSwitchSeqRef.current;
      const targetOrg = orgList.find((o) => o.id === targetOrgId);
      if (!targetOrgId || !targetOrg) {
        clearOrgAccess();
        return {
          ok: true,
          isOwner: false,
          orgPermissions: EMPTY_ORG_PERMISSIONS,
          accessLevel: "employee",
          sessionError: "",
        };
      }

      try {
        const res = await apiClient.get(`/organizations/${targetOrgId}/memberships/me`);
        if (seq !== orgSwitchSeqRef.current) {
          return { ok: false, stale: true };
        }
        const roles = Array.isArray(res.data?.roles) ? res.data.roles : [];
        const ownerFlag = roles.includes("Owner");
        const nextPerms =
          targetOrg.status !== "active"
            ? EMPTY_ORG_PERMISSIONS
            : buildOrgPermissions(res.data?.permissions);
        setIsOwner(ownerFlag);
        setOrgPermissions(nextPerms);
        return {
          ok: true,
          isOwner: ownerFlag,
          orgPermissions: nextPerms,
          accessLevel: ownerFlag
            ? "org_owner"
            : hasManagementPermission(nextPerms)
              ? "org_admin"
              : "employee",
          sessionError: "",
        };
      } catch (err) {
        if (seq !== orgSwitchSeqRef.current) {
          return { ok: false, stale: true };
        }
        const status = err?.response?.status;
        if (status === 401) {
          logout();
          return { ok: false, unauthorized: true, sessionError: "" };
        }
        if (status === 403 || status === 404) {
          clearOrgAccess();
          return {
            ok: true,
            isOwner: false,
            orgPermissions: EMPTY_ORG_PERMISSIONS,
            accessLevel: "employee",
            sessionError: "",
          };
        }
        const message = extractApiError(
          err,
          "Unable to verify organization access context. Please try again."
        );
        clearOrgAccess();
        setSessionError(message);
        return { ok: false, sessionError: message };
      }
    },
    [clearOrgAccess, logout]
  );

  const loadSession = useCallback(async (preferredOrgId = "") => {
    if (!getStoredToken()) {
      setIsPlatformAdmin(false);
      setSessionError("");
      setLoading(false);
      return { authenticated: false, sessionError: "" };
    }
    setLoading(true);
    setSessionError("");
    try {
      const [meRes, orgsRes] = await Promise.all([
        apiClient.get("/auth/me"),
        apiClient.get("/me/organizations"),
      ]);
      setUser(meRes.data);
      const orgList = Array.isArray(orgsRes.data) ? orgsRes.data : [];
      setOrganizations(orgList);

      let platformAdmin = false;
      try {
        await apiClient.get("/platform/organizations", {
          params: { page: 1, page_size: 1 },
        });
        platformAdmin = true;
      } catch (probeErr) {
        const status = probeErr?.response?.status;
        if (status === 403) {
          platformAdmin = false;
        } else if (status === 401) {
          logout();
          return { authenticated: false, unauthorized: true, sessionError: "" };
        } else {
          const message = extractApiError(
            probeErr,
            "Unable to verify platform administrator access. Please try again."
          );
          setIsPlatformAdmin(false);
          setSessionError(message);
          return { authenticated: false, sessionError: message };
        }
      }

      setIsPlatformAdmin(platformAdmin);
      if (platformAdmin) {
        setUnreadCount(0);
        clearOrgAccess();
        return {
          authenticated: true,
          isPlatformAdmin: true,
          isOwner: false,
          orgPermissions: EMPTY_ORG_PERMISSIONS,
          accessLevel: "platform_admin",
          organizations: orgList,
          activeOrgId: "",
          sessionError: "",
        };
      }

      const saved = preferredOrgId || getStoredOrganizationId();
      const matched = orgList.find((item) => item.id === saved);
      const nextOrgId = matched ? matched.id : orgList[0]?.id || "";
      setStoredOrganizationId(nextOrgId);
      setActiveOrgId(nextOrgId);
      if (nextOrgId) {
        const [, resolved] = await Promise.all([
          refreshUnreadCount(nextOrgId),
          resolveOrgAccessContext(orgList, nextOrgId),
        ]);
        if (resolved?.unauthorized) {
          return { authenticated: false, unauthorized: true, sessionError: "" };
        }
        return {
          authenticated: Boolean(resolved?.ok),
          isPlatformAdmin: false,
          isOwner: Boolean(resolved?.isOwner),
          orgPermissions: resolved?.orgPermissions || EMPTY_ORG_PERMISSIONS,
          accessLevel: resolved?.accessLevel || "employee",
          organizations: orgList,
          activeOrgId: nextOrgId,
          sessionError: resolved?.sessionError || "",
        };
      }
      clearOrgAccess();
      return {
        authenticated: true,
        isPlatformAdmin: false,
        isOwner: false,
        orgPermissions: EMPTY_ORG_PERMISSIONS,
        accessLevel: "employee",
        organizations: orgList,
        activeOrgId: "",
        sessionError: "",
      };
    } catch (err) {
      if (err?.response?.status === 401) {
        logout();
        return { authenticated: false, unauthorized: true, sessionError: "" };
      }
      const message = extractApiError(
        err,
        "Unable to load session. Please try again."
      );
      setSessionError(message);
      return { authenticated: false, sessionError: message };
    } finally {
      setLoading(false);
    }
  }, [clearOrgAccess, logout, refreshUnreadCount, resolveOrgAccessContext]);

  useEffect(() => {
    loadSession();
  }, [loadSession]);

  useEffect(() => {
    const handleUnauthorized = () => logout();
    window.addEventListener("workflowx:unauthorized", handleUnauthorized);
    return () => window.removeEventListener("workflowx:unauthorized", handleUnauthorized);
  }, [logout]);

  const login = async (email, password, { portal } = {}) => {
    const res = await apiClient.post("/auth/login", { email, password });
    const accessToken = res.data.access_token;
    setStoredToken(accessToken);
    setToken(accessToken);
    let session = await loadSession();

    // For Organization Admin login, if the user belongs to multiple organizations
    // and the default selected org is not an Owner/Admin org, check the others.
    if (
      portal === "admin" &&
      session?.authenticated &&
      !session.isPlatformAdmin &&
      session.accessLevel === "employee" &&
      session.organizations.length > 1
    ) {
      for (const org of session.organizations) {
        if (org.id === session.activeOrgId) continue;
        try {
          const memberRes = await apiClient.get(
            `/organizations/${org.id}/memberships/me`
          );
          const roles = Array.isArray(memberRes.data?.roles)
            ? memberRes.data.roles
            : [];
          const ownerFlag = roles.includes("Owner");
          const nextPerms =
            org.status !== "active"
              ? EMPTY_ORG_PERMISSIONS
              : buildOrgPermissions(memberRes.data?.permissions);
          if (ownerFlag || hasManagementPermission(nextPerms)) {
            setStoredOrganizationId(org.id);
            setActiveOrgId(org.id);
            setIsOwner(ownerFlag);
            setOrgPermissions(nextPerms);
            await refreshUnreadCount(org.id);
            session = {
              ...session,
              activeOrgId: org.id,
              isOwner: ownerFlag,
              orgPermissions: nextPerms,
              accessLevel: ownerFlag ? "org_owner" : "org_admin",
            };
            break;
          }
        } catch {
          // Continue checking remaining organizations
        }
      }
    }

    return session;
  };

  const register = async (name, email, password) => {
    await apiClient.post("/auth/register", { name, email, password });
    await login(email, password);
  };

  const selectOrganization = async (orgId) => {
    setStoredOrganizationId(orgId);
    setActiveOrgId(orgId);
    if (orgId) {
      try {
        await apiClient.post("/me/organization-context", null, {
          headers: { "X-Organization-ID": orgId },
        });
      } catch {
        // Pending organizations may still be selected for onboarding views
      }
      await Promise.all([
        refreshUnreadCount(orgId),
        resolveOrgAccessContext(organizations, orgId),
      ]);
    } else {
      orgSwitchSeqRef.current += 1;
      setUnreadCount(0);
      clearOrgAccess();
    }
  };

  const activeOrganization =
    organizations.find((o) => o.id === activeOrgId) || null;

  const canApprove = Boolean(
    orgPermissions.approveDepartment || orgPermissions.approveFinance
  );

  const accessLevel = isPlatformAdmin
    ? "platform_admin"
    : isOwner
      ? "org_owner"
      : hasManagementPermission(orgPermissions)
        ? "org_admin"
        : "employee";

  const orgConfigPermissions = {
    manageRequestTypes: orgPermissions.manageRequestTypes,
    manageRequestTemplates: orgPermissions.manageRequestTemplates,
  };

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        organizations,
        activeOrgId,
        activeOrganization,
        unreadCount,
        isPlatformAdmin,
        isOwner,
        orgPermissions,
        orgConfigPermissions,
        canApprove,
        accessLevel,
        sessionError,
        loading,
        isAuthenticated: Boolean(token && user),
        login,
        register,
        logout,
        selectOrganization,
        refreshUnreadCount,
        reloadSession: loadSession,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}

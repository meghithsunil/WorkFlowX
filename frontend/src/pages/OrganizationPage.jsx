import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Building2,
  KeyRound,
  Plus,
  Shield,
  Users,
} from "lucide-react";
import apiClient, { extractApiError } from "../api/client";
import DepartmentsPanel from "../components/organization/DepartmentsPanel";
import EmployeesPanel from "../components/organization/EmployeesPanel";
import RolesPanel from "../components/organization/RolesPanel";
import { useAuth } from "../context/AuthContext";

export default function OrganizationPage() {
  const {
    activeOrgId,
    activeOrganization,
    isOwner,
    orgPermissions,
    reloadSession,
  } = useAuth();

  const isActiveOrg = Boolean(
    activeOrgId && activeOrganization?.status === "active"
  );
  const canManageMembers = isActiveOrg && Boolean(orgPermissions?.manageMembers);
  const canManageDepartments =
    isActiveOrg && Boolean(orgPermissions?.manageDepartments);
  const canManageRoles = isActiveOrg && Boolean(orgPermissions?.manageRoles);
  const canReadDepartments =
    isActiveOrg &&
    Boolean(orgPermissions?.readOrganization || orgPermissions?.manageDepartments);

  const availableTabs = useMemo(() => {
    const tabs = [];
    if (canManageMembers) {
      tabs.push({ key: "employees", label: "Employees & Invitations" });
    }
    if (canManageDepartments) {
      tabs.push({ key: "departments", label: "Departments" });
    }
    if (canManageRoles) {
      tabs.push({ key: "roles", label: "Roles & Permissions" });
    }
    return tabs;
  }, [canManageMembers, canManageDepartments, canManageRoles]);

  const [memberships, setMemberships] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [roles, setRoles] = useState([]);
  const [permissions, setPermissions] = useState([]);
  const [invitations, setInvitations] = useState([]);
  const [accessTab, setAccessTab] = useState("");

  const [transferTargetId, setTransferTargetId] = useState("");
  const [confirmTransfer, setConfirmTransfer] = useState(false);
  const [transferring, setTransferring] = useState(false);

  const [inviteToken, setInviteToken] = useState("");
  const [accepting, setAccepting] = useState(false);

  const [orgName, setOrgName] = useState("");
  const [companyEmail, setCompanyEmail] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  useEffect(() => {
    if (availableTabs.length === 0) {
      setAccessTab("");
    } else if (!availableTabs.some((t) => t.key === accessTab)) {
      setAccessTab(availableTabs[0].key);
    }
  }, [availableTabs, accessTab]);

  const safeFetch = useCallback(async (url) => {
    try {
      const res = await apiClient.get(url);
      return { ok: true, data: Array.isArray(res.data) ? res.data : [] };
    } catch (err) {
      if (err?.response?.status === 403) {
        return { ok: true, data: [] };
      }
      return { ok: false, error: extractApiError(err, "Failed to load organization data.") };
    }
  }, []);

  const load = useCallback(async () => {
    if (!isActiveOrg) {
      setMemberships([]);
      setDepartments([]);
      setRoles([]);
      setPermissions([]);
      setInvitations([]);
      return;
    }
    setError("");
    const [mRes, dRes, rRes, pRes, iRes] = await Promise.all([
      canManageMembers
        ? safeFetch("/organization/memberships")
        : Promise.resolve({ ok: true, data: [] }),
      canReadDepartments
        ? safeFetch("/organization/departments")
        : Promise.resolve({ ok: true, data: [] }),
      canManageRoles || canManageMembers
        ? safeFetch("/organization/roles")
        : Promise.resolve({ ok: true, data: [] }),
      canManageRoles
        ? safeFetch("/organization/permissions")
        : Promise.resolve({ ok: true, data: [] }),
      canManageMembers
        ? safeFetch("/organization/invitations")
        : Promise.resolve({ ok: true, data: [] }),
    ]);

    setMemberships(mRes.data || []);
    setDepartments(dRes.data || []);
    setRoles(rRes.data || []);
    setPermissions(pRes.data || []);
    setInvitations(iRes.data || []);

    const firstErr = [mRes, dRes, rRes, pRes, iRes].find((r) => !r.ok);
    if (firstErr) {
      setError(firstErr.error);
    }
  }, [
    isActiveOrg,
    canManageMembers,
    canReadDepartments,
    canManageRoles,
    safeFetch,
  ]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!confirmTransfer || transferring) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setConfirmTransfer(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmTransfer, transferring]);

  const eligibleTransferTargets = memberships.filter(
    (m) => m.status === "active" && m.id !== activeOrganization?.membership_id
  );

  useEffect(() => {
    if (
      eligibleTransferTargets.length > 0 &&
      !eligibleTransferTargets.some((m) => m.id === transferTargetId)
    ) {
      setTransferTargetId(eligibleTransferTargets[0].id);
    } else if (eligibleTransferTargets.length === 0) {
      setTransferTargetId("");
    }
  }, [eligibleTransferTargets, transferTargetId]);

  const handleTransferOwner = async () => {
    if (!transferTargetId || !isOwner) return;
    setTransferring(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.post(
        `/organization/memberships/${transferTargetId}/transfer-owner`
      );
      setConfirmTransfer(false);
      setSuccess("Organization ownership transferred.");
      await reloadSession(activeOrgId);
    } catch (err) {
      setConfirmTransfer(false);
      setError(extractApiError(err, "Failed to transfer ownership."));
    } finally {
      setTransferring(false);
    }
  };

  const handleAcceptInvite = async (e) => {
    e.preventDefault();
    setAccepting(true);
    setError("");
    setSuccess("");
    try {
      const res = await apiClient.post("/organization-invitations/accept", {
        token: inviteToken.trim(),
      });
      setInviteToken("");
      setSuccess("Invitation accepted.");
      await reloadSession(res.data?.organization_id || "");
    } catch (err) {
      setError(extractApiError(err, "Failed to accept invitation."));
    } finally {
      setAccepting(false);
    }
  };

  const handleCreateOrg = async (e) => {
    e.preventDefault();
    setError("");
    setSuccess("");
    try {
      const res = await apiClient.post("/organizations", {
        name: orgName,
        company_email: companyEmail,
      });
      setOrgName("");
      setCompanyEmail("");
      setSuccess("Organization created.");
      await reloadSession(res.data?.id || "");
    } catch (err) {
      setError(extractApiError(err, "Failed to create organization."));
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight text-brand-ocean">Organization</h1>

      {error && (
        <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-sm text-amber-800">
          {error}
        </div>
      )}
      {success && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-sm text-emerald-800">
          {success}
        </div>
      )}

      {activeOrganization && (
        <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <Building2 className="w-6 h-6 text-brand-aqua shrink-0" />
            <div className="min-w-0">
              <h2 className="text-base font-semibold text-slate-900 break-words">
                {activeOrganization.name}
              </h2>
              <p className="text-xs text-slate-500 break-all">
                Slug: {activeOrganization.slug} &middot; ID: {activeOrganization.id}
              </p>
            </div>
          </div>
          <span
            className={`px-3 py-1 rounded-full text-xs font-semibold shrink-0 ${
              activeOrganization.status === "active"
                ? "bg-emerald-100 text-emerald-700"
                : "bg-amber-100 text-amber-800"
            }`}
          >
            {activeOrganization.status}
          </span>
        </div>
      )}

      {(canManageMembers || canReadDepartments || canManageRoles) && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {canManageMembers && (
            <div className="bg-white rounded-xl border border-slate-200 p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-800 mb-3">
                <Users className="w-4 h-4 text-brand-aqua" />
                Members ({memberships.length})
              </div>
              <ul className="space-y-2 text-xs text-slate-600">
                {memberships.slice(0, 8).map((m) => (
                  <li key={m.id} className="truncate font-mono">
                    {m.user_id} ({m.status})
                  </li>
                ))}
              </ul>
            </div>
          )}

          {canReadDepartments && (
            <div className="bg-white rounded-xl border border-slate-200 p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-800 mb-3">
                <Building2 className="w-4 h-4 text-brand-aqua" />
                Departments ({departments.length})
              </div>
              <ul className="space-y-2 text-xs text-slate-600">
                {departments.slice(0, 8).map((d) => (
                  <li key={d.id} className="truncate">
                    {d.name}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {canManageRoles && (
            <div className="bg-white rounded-xl border border-slate-200 p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-800 mb-3">
                <Shield className="w-4 h-4 text-brand-aqua" />
                Roles ({roles.length})
              </div>
              <ul className="space-y-2 text-xs text-slate-600">
                {roles.slice(0, 8).map((r) => (
                  <li key={r.id} className="truncate">
                    {r.name}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {isActiveOrg && availableTabs.length > 0 && (
        <div className="bg-white rounded-xl border border-slate-200 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Employees &amp; Access
              </h2>
              <p className="text-xs text-slate-500">
                Manage organization access according to your granted permissions.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {availableTabs.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setAccessTab(tab.key)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                    accessTab === tab.key
                      ? "bg-brand-aqua text-white border-brand-aqua shadow-sm"
                      : "bg-white text-ink border-surface-line hover:bg-brand-aqua-tint hover:border-brand-aqua-border"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {accessTab === "employees" && canManageMembers && (
            <EmployeesPanel
              memberships={memberships}
              invitations={invitations}
              roles={roles}
              departments={departments}
              onRefresh={load}
            />
          )}
          {accessTab === "departments" && canManageDepartments && (
            <DepartmentsPanel
              departments={departments}
              memberships={memberships}
              onRefresh={load}
            />
          )}
          {accessTab === "roles" && canManageRoles && (
            <RolesPanel
              roles={roles}
              permissions={permissions}
              onRefresh={load}
            />
          )}
        </div>
      )}

      {isActiveOrg && isOwner && canManageMembers && (
        <div className="bg-white rounded-xl border border-rose-200 p-5 space-y-3">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-600" />
            <h2 className="text-base font-semibold text-slate-900">
              Transfer Organization Ownership
            </h2>
          </div>
          <p className="text-xs text-slate-600">
            Transfer the protected Owner role to another active member in{" "}
            <strong>{activeOrganization?.name}</strong>. You will lose Owner
            privileges immediately after transfer.
          </p>
          {eligibleTransferTargets.length === 0 ? (
            <p className="text-xs text-slate-500">
              No other active members are available to receive ownership.
            </p>
          ) : (
            <div className="flex flex-col sm:flex-row gap-3">
              <select
                value={transferTargetId}
                onChange={(e) => setTransferTargetId(e.target.value)}
                className="flex-1 w-full min-w-0 px-3 py-2 border border-slate-300 rounded-lg text-xs font-mono bg-white"
              >
                {eligibleTransferTargets.map((m) => (
                  <option key={m.id} value={m.id}>
                    Membership {m.id} (User {m.user_id})
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!transferTargetId || transferring}
                onClick={() => setConfirmTransfer(true)}
                className="px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-medium disabled:opacity-50"
              >
                Transfer Ownership
              </button>
            </div>
          )}
        </div>
      )}

      {confirmTransfer && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="transfer-owner-confirm-title"
          className="fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
        >
          <div className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl p-5 sm:p-6 space-y-4">
            <h3
              id="transfer-owner-confirm-title"
              className="text-base font-semibold text-slate-900"
            >
              Confirm Ownership Transfer
            </h3>
            <p className="text-sm text-slate-600">
              Transfer ownership of <strong>{activeOrganization?.name}</strong> to
              membership <span className="font-mono text-xs">{transferTargetId}</span>?
              This action removes your Owner role immediately.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={transferring}
                onClick={() => setConfirmTransfer(false)}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={transferring}
                onClick={handleTransferOwner}
                className="px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-xs font-medium text-white disabled:opacity-50"
              >
                {transferring ? "Transferring..." : "Confirm Transfer"}
              </button>
            </div>
          </div>
        </div>
      )}

      <form
        onSubmit={handleAcceptInvite}
        className="bg-white rounded-xl border border-slate-200 p-5 space-y-3"
      >
        <h2 className="text-base font-semibold text-slate-900 flex items-center gap-2">
          <KeyRound className="w-4 h-4 text-brand-aqua" />
          Accept Organization Invitation
        </h2>
        <div className="flex flex-col sm:flex-row gap-3">
          <input
            type="text"
            required
            minLength={40}
            maxLength={128}
            value={inviteToken}
            onChange={(e) => setInviteToken(e.target.value)}
            placeholder="Paste invitation token"
            className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm font-mono"
          />
          <button
            type="submit"
            disabled={accepting}
            className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-sm font-medium disabled:opacity-50"
          >
            {accepting ? "Accepting..." : "Accept Invitation"}
          </button>
        </div>
      </form>

      <form
        onSubmit={handleCreateOrg}
        className="bg-white rounded-xl border border-slate-200 p-5 space-y-4"
      >
        <h2 className="text-base font-semibold text-slate-900 flex items-center gap-2">
          <Plus className="w-4 h-4 text-brand-aqua" />
          Create Self-Service Organization
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <input
            type="text"
            required
            value={orgName}
            onChange={(e) => setOrgName(e.target.value)}
            placeholder="Organization Name"
            className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
          />
          <input
            type="email"
            required
            value={companyEmail}
            onChange={(e) => setCompanyEmail(e.target.value)}
            placeholder="ops@company.com"
            className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
          />
        </div>
        <button
          type="submit"
          className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-sm font-medium"
        >
          Create Organization
        </button>
      </form>
    </div>
  );
}

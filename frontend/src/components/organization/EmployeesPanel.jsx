import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  MailPlus,
  Trash2,
  UserCheck,
  Users,
} from "lucide-react";
import apiClient, { extractApiError } from "../../api/client";

export default function EmployeesPanel({
  memberships,
  invitations,
  roles,
  departments,
  onRefresh,
}) {
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRoleIds, setInviteRoleIds] = useState([]);
  const [inviteDeptIds, setInviteDeptIds] = useState([]);

  const [roleTargetMemberId, setRoleTargetMemberId] = useState("");
  const [roleTargetRoleId, setRoleTargetRoleId] = useState("");

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [devToken, setDevToken] = useState("");
  const [copyFeedback, setCopyFeedback] = useState("");

  const customActiveRoles = roles.filter((r) => r.is_active && !r.is_system);
  const activeDepts = departments.filter((d) => d.is_active);
  const activeMembers = memberships.filter((m) => m.status === "active");

  const toggleId = (id, list, setter) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleInvite = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSuccess("");
    setDevToken("");
    setCopyFeedback("");
    try {
      const res = await apiClient.post("/organization/invitations", {
        email: inviteEmail.trim(),
        role_ids: inviteRoleIds,
        department_ids: inviteDeptIds,
      });
      setInviteEmail("");
      setInviteRoleIds([]);
      setInviteDeptIds([]);
      const token = res.data?.dev_invitation_token || "";
      setDevToken(token);
      if (token) {
        setSuccess(
          `Invitation created for ${res.data.email} (status: ${res.data.status}).`
        );
      } else {
        setSuccess(
          `Invitation created for ${res.data.email} (status: ${res.data.status}). Invitation token was not returned by the API.`
        );
      }
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to create invitation."));
    } finally {
      setSaving(false);
    }
  };

  const handleCopyToken = async () => {
    if (!devToken) return;
    setCopyFeedback("");
    try {
      if (!navigator?.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(devToken);
      setCopyFeedback("Token copied to clipboard.");
    } catch {
      setCopyFeedback("Unable to copy token. Please copy it manually.");
    }
  };

  const handleRevokeInvite = async (inviteId) => {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.delete(`/organization/invitations/${inviteId}`);
      setSuccess("Invitation revoked.");
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to revoke invitation."));
    } finally {
      setSaving(false);
    }
  };

  const handleStatusChange = async (membershipId, status) => {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await apiClient.patch(`/organization/memberships/${membershipId}`, { status });
      setSuccess(`Membership status updated to ${status}.`);
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, "Failed to update membership status."));
    } finally {
      setSaving(false);
    }
  };

  const handleMemberRole = async (action) => {
    const memberId = roleTargetMemberId || activeMembers[0]?.id || "";
    const roleId = roleTargetRoleId || customActiveRoles[0]?.id || "";
    if (!memberId || !roleId) {
      setError("Select an active membership and a custom active role.");
      return;
    }
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      if (action === "assign") {
        await apiClient.post(
          `/organization/memberships/${memberId}/roles/${roleId}`
        );
        setSuccess("Role assigned to member.");
      } else {
        await apiClient.delete(
          `/organization/memberships/${memberId}/roles/${roleId}`
        );
        setSuccess("Role revoked from member.");
      }
      await onRefresh();
    } catch (err) {
      setError(extractApiError(err, `Failed to ${action} role.`));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {success && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 flex items-center gap-2 text-xs text-emerald-700">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{success}</span>
        </div>
      )}
      {devToken && (
        <div className="p-3.5 rounded-lg bg-brand-aqua-tint border border-brand-aqua-border space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-brand-ocean">
              Development Invitation Token (one-time display)
            </span>
            <button
              type="button"
              onClick={handleCopyToken}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-white border border-brand-aqua-border hover:bg-brand-aqua-soft text-xs font-medium text-brand-ocean"
            >
              <Copy className="w-3.5 h-3.5" />
              Copy Token
            </button>
          </div>
          <input
            type="text"
            readOnly
            value={devToken}
            onFocus={(e) => e.target.select()}
            className="w-full px-2.5 py-1.5 rounded border border-amber-300 bg-white font-mono text-xs text-slate-900"
          />
          {copyFeedback && (
            <p className="text-xs text-amber-900">{copyFeedback}</p>
          )}
        </div>
      )}

      <form
        onSubmit={handleInvite}
        className="bg-slate-50 rounded-xl border border-slate-200 p-4 space-y-3"
      >
        <h3 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
          <MailPlus className="w-4 h-4 text-brand-aqua" />
          Invite Employee
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <input
            type="email"
            required
            value={inviteEmail}
            onChange={(e) => setInviteEmail(e.target.value)}
            placeholder="employee@company.com"
            className="md:col-span-2 px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
          />
          <button
            type="submit"
            disabled={saving}
            className="px-4 py-2 rounded-lg bg-brand-aqua hover:bg-brand-aqua-hover text-white text-xs font-medium disabled:opacity-50"
          >
            Send Invitation
          </button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="bg-white border border-slate-200 rounded-lg p-3">
            <p className="text-xs font-medium text-slate-700 mb-1.5">
              Assign Roles on Accept
            </p>
            {customActiveRoles.length === 0 ? (
              <p className="text-[11px] text-slate-400">No custom active roles available.</p>
            ) : (
              <div className="space-y-1 max-h-28 overflow-y-auto">
                {customActiveRoles.map((r) => (
                  <label key={r.id} className="flex items-center gap-2 text-xs text-slate-700">
                    <input
                      type="checkbox"
                      checked={inviteRoleIds.includes(r.id)}
                      onChange={() =>
                        toggleId(r.id, inviteRoleIds, setInviteRoleIds)
                      }
                    />
                    <span>{r.name}</span>
                  </label>
                ))}
              </div>
            )}
          </div>

          <div className="bg-white border border-slate-200 rounded-lg p-3">
            <p className="text-xs font-medium text-slate-700 mb-1.5">
              Assign Departments on Accept
            </p>
            {activeDepts.length === 0 ? (
              <p className="text-[11px] text-slate-400">No active departments available.</p>
            ) : (
              <div className="space-y-1 max-h-28 overflow-y-auto">
                {activeDepts.map((d) => (
                  <label key={d.id} className="flex items-center gap-2 text-xs text-slate-700">
                    <input
                      type="checkbox"
                      checked={inviteDeptIds.includes(d.id)}
                      onChange={() =>
                        toggleId(d.id, inviteDeptIds, setInviteDeptIds)
                      }
                    />
                    <span>{d.name}</span>
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>
      </form>

      <div className="bg-slate-50 rounded-xl border border-slate-200 p-4 space-y-3">
        <h3 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
          <UserCheck className="w-4 h-4 text-brand-aqua" />
          Assign or Revoke Role for Existing Member
        </h3>
        {activeMembers.length === 0 || customActiveRoles.length === 0 ? (
          <p className="text-xs text-slate-500">
            Requires at least one active membership and one custom active role.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <select
              value={roleTargetMemberId || activeMembers[0]?.id || ""}
              onChange={(e) => setRoleTargetMemberId(e.target.value)}
              className="md:col-span-2 w-full min-w-0 px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
            >
              {activeMembers.map((m) => (
                <option key={m.id} value={m.id}>
                  Membership {m.id} (User {m.user_id})
                </option>
              ))}
            </select>
            <select
              value={roleTargetRoleId || customActiveRoles[0]?.id || ""}
              onChange={(e) => setRoleTargetRoleId(e.target.value)}
              className="w-full min-w-0 px-3 py-2 border border-slate-300 rounded-lg text-xs bg-white"
            >
              {customActiveRoles.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => handleMemberRole("assign")}
                className="flex-1 px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-medium disabled:opacity-50"
              >
                Assign
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleMemberRole("revoke")}
                className="flex-1 px-3 py-2 rounded-lg border border-rose-300 bg-white hover:bg-rose-50 text-rose-700 text-xs font-medium disabled:opacity-50"
              >
                Revoke
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="border border-slate-200 rounded-xl overflow-hidden bg-white">
        <div className="px-4 py-3 border-b border-slate-200 bg-slate-50 flex items-center gap-2">
          <Users className="w-4 h-4 text-brand-aqua" />
          <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wide">
            Organization Memberships ({memberships.length})
          </h3>
        </div>
        {memberships.length === 0 ? (
          <p className="p-4 text-xs text-slate-500">No memberships found.</p>
        ) : (
          <div className="divide-y divide-slate-100">
            {memberships.map((m) => (
              <div
                key={m.id}
                className="p-4 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <p className="text-xs font-mono text-slate-800 break-all">
                    Membership: {m.id}
                  </p>
                  <p className="text-xs text-slate-500 font-mono break-all">
                    User: {m.user_id}
                    {m.title ? ` · ${m.title}` : ""}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs font-medium ${
                      m.status === "active"
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {m.status}
                  </span>
                  {m.status !== "removed" && (
                    <select
                      disabled={saving}
                      value={m.status}
                      onChange={(e) => handleStatusChange(m.id, e.target.value)}
                      className="px-2 py-1 border border-slate-300 rounded-lg text-xs bg-white"
                    >
                      <option value="active">active</option>
                      <option value="inactive">inactive</option>
                      <option value="removed">removed</option>
                    </select>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="border border-slate-200 rounded-xl overflow-hidden bg-white">
        <div className="px-4 py-3 border-b border-slate-200 bg-slate-50">
          <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wide">
            Invitations ({invitations.length})
          </h3>
        </div>
        {invitations.length === 0 ? (
          <p className="p-4 text-xs text-slate-500">No invitations sent yet.</p>
        ) : (
          <div className="divide-y divide-slate-100">
            {invitations.map((inv) => (
              <div
                key={inv.id}
                className="p-4 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-slate-900 break-words">{inv.email}</p>
                  <p className="text-xs text-slate-500">
                    Expires {new Date(inv.expires_at).toLocaleString()}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-slate-100 text-slate-700">
                    {inv.status}
                  </span>
                  {inv.status === "pending" && (
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => handleRevokeInvite(inv.id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-rose-200 hover:bg-rose-50 text-xs text-rose-700"
                    >
                      <Trash2 className="w-3 h-3" />
                      Revoke
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

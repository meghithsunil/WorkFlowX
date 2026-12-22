import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Briefcase, Building2, Eye, EyeOff, Lock, ShieldCheck } from "lucide-react";
import { extractApiError } from "../api/client";
import Button from "../components/ui/Button";
import { useAuth } from "../context/AuthContext";

export default function SuperAdminLoginPage() {
  const { login, logout } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const session = await login(email, password, { portal: "super_admin" });
      if (!session?.authenticated) {
        logout();
        setError(
          session?.sessionError || "Unable to verify platform administrator access."
        );
        return;
      }
      if (!session.isPlatformAdmin) {
        logout();
        setError(
          "Access denied. This console is restricted to authorized Platform Administrators only."
        );
        return;
      }
      navigate("/platform", { replace: true });
    } catch (err) {
      logout();
      setError(extractApiError(err, "Invalid email or password."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-brand-ocean px-4 py-10">
      <div className="w-full max-w-md bg-brand-ocean-hover rounded-2xl shadow-2xl border border-brand-ocean-border p-6 sm:p-8">
        <div className="flex items-center gap-3 mb-6">
          <div className="p-2.5 rounded-xl bg-brand-aqua-soft/15 border border-brand-aqua-soft/40 text-brand-aqua-soft shrink-0">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-brand-aqua-soft">
              WorkFlowX &middot; Restricted Console
            </p>
            <h1 className="text-xl font-semibold text-white">
              Super Admin Login
            </h1>
          </div>
        </div>

        <div className="mb-5 p-3 rounded-lg bg-brand-ocean border border-brand-ocean-border flex items-start gap-2.5 text-xs text-white/80">
          <Lock className="w-4 h-4 text-brand-aqua-soft shrink-0 mt-0.5" />
          <span>
            Platform-level governance access for organization approvals,
            activation, and suspension. Unauthorized login attempts are denied.
          </span>
        </div>

        {error && (
          <div
            role="alert"
            className="mb-4 p-3 rounded-lg bg-rose-950/70 border border-rose-400/40 text-sm text-rose-100"
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="super-admin-email"
              className="block text-sm font-medium text-white/90 mb-1"
            >
              Platform Administrator Email
            </label>
            <input
              id="super-admin-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full px-3 py-2 bg-brand-ocean border border-brand-ocean-border rounded-lg text-sm text-white placeholder-white/45 focus:outline-none focus:ring-2 focus:ring-brand-aqua-soft focus:border-brand-aqua-soft"
              placeholder="platform-admin@workflowx.local"
            />
          </div>
          <div>
            <label
              htmlFor="super-admin-password"
              className="block text-sm font-medium text-white/90 mb-1"
            >
              Password
            </label>
            <div className="relative">
              <input
                id="super-admin-password"
                type={showPassword ? "text" : "password"}
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2 pr-10 bg-brand-ocean border border-brand-ocean-border rounded-lg text-sm text-white placeholder-white/45 focus:outline-none focus:ring-2 focus:ring-brand-aqua-soft focus:border-brand-aqua-soft"
                placeholder="••••••••••••"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                className="absolute inset-y-0 right-0 px-3 flex items-center text-white/60 hover:text-white"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>
          <Button
            type="submit"
            variant="accent"
            size="lg"
            loading={submitting}
            className="w-full font-semibold"
          >
            {submitting ? "Verifying Credentials..." : "Enter Platform Console"}
          </Button>
        </form>

        <div className="mt-6 pt-5 border-t border-brand-ocean-border">
          <p className="text-[11px] font-medium uppercase tracking-wider text-white/50 text-center mb-3">
            Not a Platform Administrator?
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <Link
              to="/login"
              className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border border-brand-ocean-border bg-brand-ocean hover:bg-brand-aqua/25 text-xs font-medium text-white/85 transition-colors"
            >
              <Briefcase className="w-3.5 h-3.5 text-brand-aqua-soft" />
              Employee Login
            </Link>
            <Link
              to="/admin/login"
              className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border border-brand-ocean-border bg-brand-ocean hover:bg-brand-aqua/25 text-xs font-medium text-white/85 transition-colors"
            >
              <Building2 className="w-3.5 h-3.5 text-brand-aqua-soft" />
              Org Admin Login
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}

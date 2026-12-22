import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Briefcase, Building2, Eye, EyeOff, ShieldCheck } from "lucide-react";
import { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import Button from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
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
      const session = await login(email, password, { portal: "employee" });
      if (!session?.authenticated) {
        logout();
        setError(
          session?.sessionError || "Unable to verify your session. Please try again."
        );
        return;
      }
      if (session.isPlatformAdmin) {
        logout();
        setError(
          "This account is a Platform Administrator. Please sign in through the Super Admin Portal."
        );
        return;
      }
      if (session.accessLevel === "org_owner" || session.accessLevel === "org_admin") {
        logout();
        setError(
          "This account has organization administration privileges. Please sign in through the Organization Admin Portal."
        );
        return;
      }
      navigate("/", { replace: true });
    } catch (err) {
      logout();
      setError(extractApiError(err, "Invalid email or password."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-surface-canvas px-4 py-10">
      <Card className="w-full max-w-md p-6 sm:p-8 shadow-card-hover">
        <div className="flex items-center gap-3 mb-5">
          <div className="p-2.5 rounded-xl bg-brand-aqua text-white shadow-sm shrink-0">
            <Briefcase className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <p className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-brand-aqua-hover">
              <span className="w-1.5 h-1.5 rounded-full bg-brand-ocean" aria-hidden="true" />
              WorkFlowX &middot; Employee Workspace
            </p>
            <h1 className="text-xl font-semibold text-ink">Employee Sign In</h1>
          </div>
        </div>

        <p className="text-xs text-ink-muted mb-5">
          Submit requests, track status history, and manage your notifications.
        </p>

        {error && (
          <Alert variant="error" className="mb-4">
            {error}
          </Alert>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="employee-email" className="wfx-label">
              Work Email
            </label>
            <input
              id="employee-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="wfx-input"
              placeholder="you@company.com"
            />
          </div>
          <div>
            <label htmlFor="employee-password" className="wfx-label">
              Password
            </label>
            <div className="relative">
              <input
                id="employee-password"
                type={showPassword ? "text" : "password"}
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="wfx-input pr-10"
                placeholder="••••••••••••"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                className="absolute inset-y-0 right-0 px-3 flex items-center text-ink-muted hover:text-ink"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>
          <Button
            type="submit"
            variant="primary"
            size="lg"
            loading={submitting}
            className="w-full"
          >
            {submitting ? "Signing in..." : "Sign in to Workspace"}
          </Button>
        </form>

        <p className="mt-5 text-center text-sm text-ink-muted">
          Don&apos;t have an account?{" "}
          <Link
            to="/register"
            className="text-brand-aqua hover:text-brand-aqua-hover hover:underline font-medium"
          >
            Create one
          </Link>
        </p>

        <div className="mt-6 pt-5 border-t border-surface-line">
          <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted text-center mb-3">
            Other Portals
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <Link
              to="/admin/login"
              className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border border-surface-line bg-surface-canvas hover:bg-brand-aqua-tint hover:border-brand-aqua-border text-xs font-medium text-ink transition-colors"
            >
              <Building2 className="w-3.5 h-3.5 text-brand-aqua" />
              Org Admin Login
            </Link>
            <Link
              to="/super-admin/login"
              className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border border-surface-line bg-surface-canvas hover:bg-brand-aqua-tint hover:border-brand-aqua-border text-xs font-medium text-ink transition-colors"
            >
              <ShieldCheck className="w-3.5 h-3.5 text-brand-ocean" />
              Super Admin Login
            </Link>
          </div>
        </div>
      </Card>
    </div>
  );
}

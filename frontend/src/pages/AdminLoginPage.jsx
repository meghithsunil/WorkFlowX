import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Briefcase, Building2, CheckCircle2, Eye, EyeOff, ShieldCheck } from "lucide-react";
import { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import AuthBackdrop from "../components/ui/AuthBackdrop";
import BrandLogo from "../components/ui/BrandLogo";
import Button from "../components/ui/Button";
import { useAuth } from "../context/AuthContext";

export default function AdminLoginPage() {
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
      const session = await login(email, password, { portal: "admin" });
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
          "Platform Administrator accounts must sign in through the Super Admin Portal."
        );
        return;
      }
      if (session.accessLevel !== "org_owner" && session.accessLevel !== "org_admin") {
        logout();
        setError(
          "Access denied. This portal is restricted to Organization Owners and authorized Administrators. Employees should use the Employee Login."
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
    <div className="relative overflow-hidden min-h-screen flex items-center justify-center bg-surface-canvas px-4 py-10">
      <AuthBackdrop variant="light" />
      <div className="relative z-10 wfx-auth-card-enter w-full max-w-4xl grid grid-cols-1 md:grid-cols-12 bg-surface-card/95 backdrop-blur-md rounded-2xl shadow-card-hover border border-surface-line overflow-hidden">
        <div className="md:col-span-5 bg-brand-ocean text-white p-6 sm:p-8 flex flex-col justify-between">
          <div className="space-y-6">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-brand-aqua/20 border border-brand-aqua-soft/30 text-brand-aqua-soft text-xs font-medium">
              <Building2 className="w-3.5 h-3.5" />
              Organization Administration
            </div>
            <div>
              <BrandLogo
                variant="dark"
                size="md"
                subtitle="Admin Portal"
                animate
                className="mb-3"
              />
              <p className="mt-2 text-sm text-white/75 leading-relaxed">
                Dedicated access for Organization Owners and authorized
                Administrators managing members, departments, roles, and request
                configurations.
              </p>
            </div>
            <ul className="hidden md:block space-y-3 text-xs text-white/80">
              <li className="flex items-start gap-2">
                <CheckCircle2 className="w-4 h-4 text-brand-aqua-soft shrink-0 mt-0.5" />
                <span>Role and permission-verified tenant access</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle2 className="w-4 h-4 text-brand-aqua-soft shrink-0 mt-0.5" />
                <span>Organization structure, departments &amp; workflows</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle2 className="w-4 h-4 text-brand-aqua-soft shrink-0 mt-0.5" />
                <span>Scoped strictly to your authorized organization(s)</span>
              </li>
            </ul>
          </div>
          <p className="mt-4 md:mt-8 text-[11px] text-white/55">
            Access is verified against your live organization membership and
            assigned permissions.
          </p>
        </div>

        <div className="md:col-span-7 p-6 sm:p-8 flex flex-col justify-center">
          <div className="mb-6">
            <p className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-brand-aqua-hover">
              <span className="w-1.5 h-1.5 rounded-full bg-brand-ocean" aria-hidden="true" />
              Authorized Personnel Only
            </p>
            <h1 className="text-[17px] sm:text-2xl font-semibold text-ink mt-1 whitespace-nowrap">
              Organization Admin Sign In
            </h1>
            <p className="text-xs text-ink-muted mt-1">
              Sign in with your Organization Owner or Administrator account.
            </p>
          </div>

          {error && (
            <Alert variant="error" className="mb-4">
              {error}
            </Alert>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="admin-email" className="wfx-label">
                Administrator Email
              </label>
              <input
                id="admin-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="wfx-input"
                placeholder="admin@organization.com"
              />
            </div>
            <div>
              <label htmlFor="admin-password" className="wfx-label">
                Password
              </label>
              <div className="relative">
                <input
                  id="admin-password"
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
              className="w-full wfx-btn-sweep"
            >
              {submitting ? "Verifying Access..." : "Sign in to Admin Portal"}
            </Button>
          </form>

          <div className="mt-6 pt-5 border-t border-surface-line">
            <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted text-center mb-3">
              Switch Portal
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <Link
                to="/login"
                className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border border-surface-line bg-surface-canvas hover:bg-brand-aqua-tint hover:border-brand-aqua-border text-xs font-medium text-ink transition-colors"
              >
                <Briefcase className="w-3.5 h-3.5 text-brand-aqua" />
                Employee Login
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
        </div>
      </div>
    </div>
  );
}

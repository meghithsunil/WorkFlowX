import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Eye, EyeOff } from "lucide-react";
import { extractApiError } from "../api/client";
import Alert from "../components/ui/Alert";
import AuthBackdrop from "../components/ui/AuthBackdrop";
import BrandLogo from "../components/ui/BrandLogo";
import Button from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../context/AuthContext";

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState("");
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
      await register(name, email, password);
      navigate("/");
    } catch (err) {
      setError(extractApiError(err, "Registration failed."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative overflow-hidden min-h-screen flex items-center justify-center bg-surface-canvas px-4 py-10">
      <AuthBackdrop variant="light" />
      <Card className="relative z-10 wfx-auth-card-enter w-full max-w-md p-6 sm:p-8 bg-white/95 backdrop-blur-md shadow-card-hover">
        <div className="mb-5">
          <BrandLogo variant="light" size="md" animate />
          <h1 className="text-xl font-semibold text-ink mt-4">
            Create WorkFlowX Account
          </h1>
        </div>

        <p className="text-xs text-ink-muted mb-5">
          Minimum 12-character password required.
        </p>

        {error && (
          <Alert variant="error" className="mb-4">
            {error}
          </Alert>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="register-name" className="wfx-label">
              Full name
            </label>
            <input
              id="register-name"
              type="text"
              required
              autoComplete="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="wfx-input"
              placeholder="Jane Doe"
            />
          </div>
          <div>
            <label htmlFor="register-email" className="wfx-label">
              Email
            </label>
            <input
              id="register-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="wfx-input"
              placeholder="jane@company.com"
            />
          </div>
          <div>
            <label htmlFor="register-password" className="wfx-label">
              Password
            </label>
            <div className="relative">
              <input
                id="register-password"
                type={showPassword ? "text" : "password"}
                required
                minLength={12}
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="wfx-input pr-10"
                placeholder="At least 12 characters"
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
            {submitting ? "Creating account..." : "Create account"}
          </Button>
        </form>

        <p className="mt-6 text-center text-sm text-ink-muted">
          Already have an account?{" "}
          <Link
            to="/login"
            className="text-brand-aqua hover:text-brand-aqua-hover hover:underline font-medium"
          >
            Sign in
          </Link>
        </p>
      </Card>
    </div>
  );
}

// free signals: https://194-242-56-10.sslip.io/m/gh
"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";
import { ApiError, api } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.login(email, password);
      // Only allow internal redirect targets.
      const next = params.get("next");
      router.replace(next && next.startsWith("/dashboard") ? next : "/dashboard");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Login failed");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate>
      <label className="field">
        <span>Email</span>
        <input
          className="input"
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </label>
      <label className="field">
        <span>Password</span>
        <input
          className="input"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      <button className="btn primary" style={{ width: "100%" }} disabled={busy || !email || !password}>
        {busy ? "Signing in…" : "Sign in"}
      </button>
      {error && <div className="error" role="alert">{error}</div>}
    </form>
  );
}

export default function LoginPage() {
  return (
    <main className="login-wrap">
      <div className="panel login-card">
        <div className="panel-body">
          <div className="brand">
            <div className="brand-mark">AT</div>
            <div>
              <h1>AI Trading Platform</h1>
              <small>Operator console</small>
            </div>
          </div>
          <Suspense>
            <LoginForm />
          </Suspense>
        </div>
      </div>
    </main>
  );
}

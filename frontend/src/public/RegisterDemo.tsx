import { useState } from "react";
import type { FormEvent } from "react";
import { registerCustomerDemo } from "../api";

export function RegisterDemo() {
  const [submitted, setSubmitted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await registerCustomerDemo(
        String(form.get("username")), String(form.get("email")), String(form.get("password")),
      );
      setSubmitted(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "CivicLoop could not register your account.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-shell">
      {submitted ? (
        <section className="login-card" aria-labelledby="demo-ready">
          <h1 id="demo-ready">Your demo is ready</h1>
          <p>Sign in with the username and password you just created.</p>
          <a className="button button--primary" href="/customer-login">Sign in to your demo</a>
        </section>
      ) : (
        <form className="login-card" onSubmit={submit}>
          <a className="public-brand" href="/">CivicLoop</a>
          <h1>Request a CivicLoop demo</h1>
          <p>Create an account to explore a private workspace with a fictional event and simulated approvals.</p>
          {error && <div className="inline-error" role="alert">{error}</div>}
          <label>
            <span>Username</span>
            <input name="username" autoComplete="username" minLength={3} maxLength={40} required />
          </label>
          <label>
            <span>Email address</span>
            <input name="email" type="email" autoComplete="email" maxLength={254} required />
          </label>
          <label>
            <span>Password</span>
            <input name="password" type="password" autoComplete="new-password" minLength={12} maxLength={128} required />
          </label>
          <button className="button button--primary" disabled={busy} type="submit">
            {busy ? "Creating account…" : "Create account and request demo"}
          </button>
          <a className="public-link" href="/customer-login">Already registered? Sign in</a>
        </form>
      )}
    </main>
  );
}

"use client";
import * as React from "react";
import { Zap } from "lucide-react";
import { api, setToken } from "@/lib/api";
import { Button, ErrorBox, Input } from "@/components/ui";

type AuthConfig = { login_required: boolean; registration_open: boolean };

/** Username + password sign-in and "Create account" (multi-user mode). */
export function LoginScreen({ config, onDone }: { config: AuthConfig; onDone: () => void }) {
  const [mode, setMode] = React.useState<"login" | "register">("login");
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [confirm, setConfirm] = React.useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null);
    if (mode === "register" && password !== confirm) { setError("The two passwords do not match"); return; }
    setBusy(true);
    try {
      const d = await api<{ token: string }>(mode === "login" ? "/auth/login" : "/auth/register", { method: "POST", body: { username, password } });
      setToken(d.token); onDone();
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="grid min-h-screen place-items-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-line bg-panel p-6">
        <div className="flex items-center gap-2">
          <span className="grid h-8 w-8 place-items-center rounded-md bg-gradient-to-br from-teal to-blue text-[#04201c]"><Zap className="h-4 w-4" strokeWidth={2.5} /></span>
          <span className="text-xl font-semibold tracking-tight">Fanta<span className="text-teal">Ball</span></span>
        </div>
        {config.registration_open && (
          <div role="tablist" className="grid grid-cols-2 gap-1 rounded-md bg-panel2 p-1 text-sm">
            {(["login", "register"] as const).map((m) => (
              <button key={m} type="button" role="tab" aria-selected={mode === m} onClick={() => { setMode(m); setError(null); }}
                className={`rounded py-1.5 ${mode === m ? "bg-panel text-teal" : "text-ink3 hover:text-ink"}`}>{m === "login" ? "Sign in" : "Create account"}</button>))}
          </div>)}
        {error && <ErrorBox message={error} />}
        <Input aria-label="Username" placeholder="Username" autoComplete="username" autoCapitalize="none" value={username} onChange={(e) => setUsername(e.target.value)} maxLength={20} required />
        <Input aria-label="Password" type="password" placeholder={mode === "register" ? "Password (8+ characters)" : "Password"} autoComplete={mode === "register" ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} minLength={mode === "register" ? 8 : undefined} required />
        {mode === "register" && <Input aria-label="Confirm password" type="password" placeholder="Confirm password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />}
        <Button type="submit" variant="primary" disabled={busy} className="w-full">{mode === "login" ? "Sign in" : "Create account"}</Button>
        {mode === "register" && <p className="text-[11px] text-ink3">3-20 letters, numbers or underscores. Passwords are stored hashed.</p>}
      </form>
    </div>
  );
}

export async function fetchAuthConfig(): Promise<AuthConfig | null> {
  try { return await api<AuthConfig>("/auth/config"); } catch { return null; }
}

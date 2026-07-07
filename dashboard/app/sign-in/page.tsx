"use client"

import { useState, type FormEvent } from "react"
import { useRouter } from "next/navigation"
import { Loader2, ArrowRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { login, signup, verifyEmail, oauthUrl } from "@/lib/auth"
import { cn } from "@/lib/utils"

function GoogleIcon() {
  return (
    <svg viewBox="0 0 18 18" aria-hidden className="size-4">
      <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z" />
      <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z" />
      <path fill="#FBBC05" d="M3.97 10.72a5.4 5.4 0 0 1 0-3.44V4.95H.96a9 9 0 0 0 0 8.1l3.01-2.33z" />
      <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58C13.46.9 11.43 0 9 0A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z" />
    </svg>
  )
}

const fieldClass =
  "w-full rounded-md border border-border bg-secondary px-3 py-2 font-mono text-sm text-foreground outline-none transition-colors placeholder:text-muted-foreground/50 hover:border-running/50 focus:border-running disabled:cursor-not-allowed disabled:opacity-60"

function LogoMark() {
  return (
    <div className="flex h-9 w-9 items-center justify-center rounded-[3px] border border-running/40 bg-running/10">
      <svg width="20" height="20" viewBox="0 0 18 18" fill="none" aria-hidden className="text-running">
        <rect x="2" y="3.5" width="14" height="2" fill="currentColor" />
        <rect x="2" y="8" width="9" height="2" fill="currentColor" opacity="0.7" />
        <rect x="2" y="12.5" width="5" height="2" fill="currentColor" opacity="0.45" />
        <rect x="15" y="2.5" width="1.5" height="13" fill="currentColor" />
      </svg>
    </div>
  )
}

type Mode = "signin" | "register" | "verify"

export default function SignInPage() {
  const router = useRouter()
  const [mode, setMode] = useState<Mode>("signin")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [code, setCode] = useState("")
  const [busy, setBusy] = useState<null | "form" | "google">(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null); setNotice(null); setBusy("form")
    try {
      if (mode === "signin") {
        await login(email, password)
        router.push("/race")
      } else if (mode === "register") {
        await signup(email, password, email.split("@")[0])
        setNotice("Account created — check your email for a 6-digit code.")
        setMode("verify")
      } else {
        await verifyEmail(email, code)
        await login(email, password) // password still in state from register step
        router.push("/race")
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong")
    } finally {
      setBusy(null)
    }
  }

  function onGoogle() {
    setError(null); setBusy("google")
    const origin = typeof window !== "undefined" ? window.location.origin : ""
    window.location.assign(oauthUrl("google", `${origin}/callback`))
  }

  const titles: Record<Mode, [string, string]> = {
    signin: ["Operator sign-in", "Authenticate to launch supervised agent races."],
    register: ["Create account", "Register to get 10 free run credits."],
    verify: ["Verify email", "Enter the 6-digit code we emailed you."],
  }
  const [title, sub] = titles[mode]

  return (
    <main className="relative flex min-h-dvh items-center justify-center overflow-hidden bg-background px-4 py-10 font-sans">
      <div className="rj-grid pointer-events-none absolute inset-0 opacity-60" aria-hidden />
      <div
        className="pointer-events-none absolute -top-40 left-1/2 h-[420px] w-[620px] -translate-x-1/2 rounded-full opacity-25 blur-3xl"
        style={{ background: "radial-gradient(closest-side, var(--running), transparent)" }}
        aria-hidden
      />

      <div className="relative w-full max-w-[400px]">
        <div className="mb-3 flex items-center justify-between px-1">
          <span className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
            <span className="rj-pulse inline-block h-1.5 w-1.5 rounded-full bg-running" aria-hidden />
            Secure terminal · operator auth
          </span>
          <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground/60">v0.1</span>
        </div>

        <div className="relative overflow-hidden rounded-md border border-border bg-card">
          <div className="pointer-events-none absolute inset-y-0 left-0 w-1 bg-running" aria-hidden />

          <div className="px-7 pb-7 pt-6">
            <div className="mb-6 flex items-center gap-2.5">
              <LogoMark />
              <span className="font-mono text-sm font-bold tracking-tight text-foreground">
                RaceJudge
                <span className="ml-1 text-muted-foreground/70">/ {mode === "register" ? "register" : "sign in"}</span>
              </span>
            </div>

            <h1 className="text-lg font-bold tracking-tight text-foreground">{title}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{sub}</p>

            <form onSubmit={onSubmit} className="mt-6 flex flex-col gap-4">
              {mode !== "verify" && (
                <>
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor="email" className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Email</label>
                    <input id="email" type="email" autoComplete="email" required value={email}
                      onChange={(e) => setEmail(e.target.value)} disabled={busy !== null}
                      placeholder="operator@racejudge.dev" className={fieldClass} />
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor="password" className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      {mode === "register" ? "Choose a password" : "Access key"}
                    </label>
                    <input id="password" type="password" autoComplete={mode === "register" ? "new-password" : "current-password"}
                      required value={password} onChange={(e) => setPassword(e.target.value)} disabled={busy !== null}
                      placeholder="••••••••••••" className={fieldClass} />
                    {mode === "register" && (
                      <span className="font-mono text-[10px] text-muted-foreground/70">8+ chars · upper, lower, number, special</span>
                    )}
                  </div>
                </>
              )}

              {mode === "verify" && (
                <div className="flex flex-col gap-1.5">
                  <label htmlFor="code" className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">6-digit code</label>
                  <input id="code" inputMode="numeric" required value={code}
                    onChange={(e) => setCode(e.target.value)} disabled={busy !== null}
                    placeholder="000000" className={cn(fieldClass, "tracking-[0.5em]")} />
                </div>
              )}

              {error && (
                <div className="rj-line-in flex items-start gap-2 rounded-md border border-cut/40 bg-cut/10 px-3 py-2">
                  <span className="mt-px font-mono text-xs text-cut" aria-hidden>✕</span>
                  <span className="font-mono text-xs leading-relaxed text-cut">{error}</span>
                </div>
              )}
              {notice && (
                <div className="flex items-start gap-2 rounded-md border border-running/40 bg-running/10 px-3 py-2">
                  <span className="mt-px font-mono text-xs text-running" aria-hidden>✓</span>
                  <span className="font-mono text-xs leading-relaxed text-running">{notice}</span>
                </div>
              )}

              <Button type="submit" disabled={busy !== null}
                className="mt-1 h-9 w-full bg-running font-mono text-sm font-semibold text-running-foreground hover:bg-running/90 disabled:opacity-60">
                {busy === "form" ? (<><Loader2 className="animate-spin" /> Working…</>) : (
                  <>{mode === "signin" ? "Sign in" : mode === "register" ? "Create account" : "Verify & continue"} <ArrowRight /></>
                )}
              </Button>
            </form>

            {mode !== "verify" && (
              <>
                <div className="my-5 flex items-center gap-3">
                  <div className="h-px flex-1 bg-border" />
                  <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground/60">or</span>
                  <div className="h-px flex-1 bg-border" />
                </div>
                <Button type="button" variant="outline" onClick={onGoogle} disabled={busy !== null}
                  className="h-9 w-full font-mono text-sm font-medium">
                  {busy === "google" ? <Loader2 className="animate-spin" /> : <GoogleIcon />}
                  Continue with Google
                </Button>
              </>
            )}
          </div>

          <div className="border-t border-border bg-secondary/30 px-7 py-3.5">
            {mode === "signin" ? (
              <p className="font-mono text-[11px] leading-relaxed text-muted-foreground">
                No account?{" "}
                <button onClick={() => { setMode("register"); setError(null); setNotice(null) }} className="text-running/90 transition-colors hover:text-running">Create one</button>
                {" "}— 10 free credits.
              </p>
            ) : (
              <p className="font-mono text-[11px] leading-relaxed text-muted-foreground">
                Already have an account?{" "}
                <button onClick={() => { setMode("signin"); setError(null); setNotice(null) }} className="text-running/90 transition-colors hover:text-running">Sign in</button>
              </p>
            )}
          </div>
        </div>

        <p className="mt-4 px-1 text-center font-mono text-[10px] uppercase tracking-widest text-muted-foreground/50">
          Runs metered in credits · every LLM call routed through RaceJudge GPUs
        </p>
      </div>
    </main>
  )
}

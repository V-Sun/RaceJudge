"use client"

/**
 * Browser auth via Butterbase's REST auth API. These routes are scoped by app_id
 * and need NO anon key, so they work directly from the static frontend.
 *   POST /auth/{app_id}/signup | login | verify-email
 *   GET  /auth/{app_id}/oauth/{provider}?redirect_to=...
 */
const APP = process.env.NEXT_PUBLIC_BUTTERBASE_APP_ID || "app_zlw3bkap4om3"
const BASE = `https://api.butterbase.ai/auth/${APP}`
const TOKEN_KEY = "rj_token"
const USER_KEY = "rj_user"

export interface AuthUser {
  id: string
  email: string
  display_name?: string
  email_verified?: boolean
}

async function post(path: string, body: Record<string, unknown>) {
  const r = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(data?.message || data?.error || `Request failed (${r.status})`)
  return data
}

export async function login(email: string, password: string): Promise<AuthUser> {
  const d = await post("/login", { email, password })
  if (typeof window !== "undefined") {
    if (d.access_token) localStorage.setItem(TOKEN_KEY, d.access_token)
    if (d.user) localStorage.setItem(USER_KEY, JSON.stringify(d.user))
  }
  return d.user as AuthUser
}

export async function signup(email: string, password: string, displayName?: string) {
  return post("/signup", { email, password, display_name: displayName })
}

export async function verifyEmail(email: string, code: string) {
  return post("/verify-email", { email, code })
}

export function oauthUrl(provider: "google" | "github", redirectTo: string) {
  return `${BASE}/oauth/${provider}?redirect_to=${encodeURIComponent(redirectTo)}`
}

export function getToken(): string | null {
  return typeof window !== "undefined" ? localStorage.getItem(TOKEN_KEY) : null
}

export function getUser(): AuthUser | null {
  if (typeof window === "undefined") return null
  const raw = localStorage.getItem(USER_KEY)
  return raw ? (JSON.parse(raw) as AuthUser) : null
}

export function isSignedIn(): boolean {
  return !!getToken()
}

export function signOut() {
  if (typeof window === "undefined") return
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

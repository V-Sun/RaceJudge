import { createClient } from "@butterbase/sdk"

/**
 * Butterbase client (auth + DB). Config comes from public env vars so the
 * browser SDK can initialize; the anon key is safe to expose (row-level rules
 * enforce access). Fill these in .env.local — see .env.local.example.
 */
const appId = process.env.NEXT_PUBLIC_BUTTERBASE_APP_ID
const anonKey = process.env.NEXT_PUBLIC_BUTTERBASE_ANON_KEY
const apiUrl = process.env.NEXT_PUBLIC_BUTTERBASE_API_URL ?? "https://api.butterbase.ai"

if (!appId) {
  // Loud in dev, harmless in prod build (env injected at deploy).
  console.warn("[butterbase] NEXT_PUBLIC_BUTTERBASE_APP_ID is not set — auth calls will fail until configured.")
}

export const butterbase = createClient({
  appId: appId ?? "",
  apiUrl,
  anonKey,
})

export type OAuthProvider = "github" | "google"

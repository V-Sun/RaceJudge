import { createClient } from "@butterbase/sdk"

/**
 * SERVER-ONLY Butterbase client. Credit balances must be written by trusted
 * server code (Stripe webhook, run kickoff) — never the browser — so this uses a
 * service key that stays in server env only. Do NOT import this from a client
 * component. Provide BUTTERBASE_SERVICE_KEY in server env (.env.local / deploy).
 */
if (typeof window !== "undefined") {
  throw new Error("butterbase-server must only be used on the server")
}

const appId = process.env.NEXT_PUBLIC_BUTTERBASE_APP_ID ?? ""
const apiUrl = process.env.NEXT_PUBLIC_BUTTERBASE_API_URL ?? "https://api.butterbase.ai"
const serviceKey = process.env.BUTTERBASE_SERVICE_KEY

export const butterbaseAdmin = createClient({
  appId,
  apiUrl,
  // service key grants trusted server writes; falls back to anon if unset (dev)
  anonKey: serviceKey ?? process.env.NEXT_PUBLIC_BUTTERBASE_ANON_KEY,
})

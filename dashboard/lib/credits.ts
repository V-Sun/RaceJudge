import "server-only"
import { butterbaseAdmin } from "./butterbase-server"

/**
 * Server-side credit ledger. NOTE: grant/deduct are read-modify-write, which is
 * fine for the demo but not concurrency-safe — before real traffic, move these to
 * an atomic Butterbase server function (increment/decrement) to prevent double-spend.
 */

function firstRow<T>(data: unknown): T | null {
  if (Array.isArray(data)) return (data[0] as T) ?? null
  return (data as T) ?? null
}

export async function getBalance(userId: string): Promise<number> {
  const { data } = await butterbaseAdmin.from("credits").select("balance").eq("user_id", userId).limit(1)
  const row = firstRow<{ balance: number }>(data)
  return row?.balance ?? 0
}

export async function grantCredits(userId: string, credits: number, stripeSessionId?: string): Promise<number> {
  // idempotency: if we already recorded this Stripe session, do nothing
  if (stripeSessionId) {
    const { data } = await butterbaseAdmin
      .from("transactions")
      .select("id")
      .eq("stripe_session_id", stripeSessionId)
      .limit(1)
    if (firstRow(data)) return getBalance(userId)
    await butterbaseAdmin.from("transactions").insert({
      user_id: userId,
      credits,
      stripe_session_id: stripeSessionId,
      status: "paid",
    })
  }
  const current = await getBalance(userId)
  const next = current + credits
  const { data: existing } = await butterbaseAdmin.from("credits").select("user_id").eq("user_id", userId).limit(1)
  if (firstRow(existing)) {
    await butterbaseAdmin.from("credits").update({ balance: next }).eq("user_id", userId)
  } else {
    await butterbaseAdmin.from("credits").insert({ user_id: userId, balance: next })
  }
  return next
}

export async function deductCredits(userId: string, credits: number): Promise<number> {
  const current = await getBalance(userId)
  if (current < credits) throw new Error("INSUFFICIENT_CREDITS")
  const next = current - credits
  await butterbaseAdmin.from("credits").update({ balance: next }).eq("user_id", userId)
  return next
}

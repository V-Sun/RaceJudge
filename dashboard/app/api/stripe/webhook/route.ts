import { NextResponse, type NextRequest } from "next/server"
import type Stripe from "stripe"
import { getStripe } from "@/lib/stripe"
import { grantCredits } from "@/lib/credits"

export const runtime = "nodejs"

/** Stripe webhook: on paid checkout, credit the user's balance (idempotent). */
export async function POST(req: NextRequest) {
  const sig = req.headers.get("stripe-signature") ?? ""
  const secret = process.env.STRIPE_WEBHOOK_SECRET ?? ""
  const body = await req.text() // raw body required for signature verification

  let event: Stripe.Event
  try {
    event = getStripe().webhooks.constructEvent(body, sig, secret)
  } catch {
    return NextResponse.json({ error: "invalid signature" }, { status: 400 })
  }

  if (event.type === "checkout.session.completed") {
    const s = event.data.object as Stripe.Checkout.Session
    const userId = s.metadata?.userId
    const credits = Number.parseInt(s.metadata?.credits ?? "0", 10)
    if (userId && credits > 0) {
      try {
        await grantCredits(userId, credits, s.id)
      } catch (err) {
        console.error("[stripe/webhook] grantCredits failed", err)
        return NextResponse.json({ error: "credit grant failed" }, { status: 500 })
      }
    }
  }
  return NextResponse.json({ received: true })
}

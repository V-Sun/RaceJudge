import { NextResponse, type NextRequest } from "next/server"
import { getStripe } from "@/lib/stripe"
import { packById } from "@/lib/credit-packs"

export const runtime = "nodejs"

/** Create a Stripe Checkout session for a credit pack. Body: { packId, userId }. */
export async function POST(req: NextRequest) {
  try {
    const { packId, userId } = await req.json()
    const pack = packById(packId)
    if (!pack) return NextResponse.json({ error: "unknown pack" }, { status: 400 })
    if (!userId) return NextResponse.json({ error: "not signed in" }, { status: 401 })

    const origin = req.headers.get("origin") ?? new URL(req.url).origin
    const session = await getStripe().checkout.sessions.create({
      mode: "payment",
      line_items: [
        pack.stripePriceId
          ? { price: pack.stripePriceId, quantity: 1 }
          : {
              quantity: 1,
              price_data: {
                currency: "usd",
                unit_amount: pack.priceUsd * 100,
                product_data: { name: `RaceJudge — ${pack.name} (${pack.credits} credits)` },
              },
            },
      ],
      success_url: `${origin}/?checkout=success`,
      cancel_url: `${origin}/?checkout=cancel`,
      metadata: { userId, packId, credits: String(pack.credits) },
    })
    return NextResponse.json({ url: session.url })
  } catch (err) {
    const msg = err instanceof Error ? err.message : "checkout failed"
    return NextResponse.json({ error: msg }, { status: 500 })
  }
}

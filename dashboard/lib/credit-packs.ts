export interface CreditPack {
  id: string
  name: string
  credits: number
  priceUsd: number
  /** Optional pre-made Stripe Price id; if absent we build price_data inline. */
  stripePriceId?: string
}

export const CREDIT_PACKS: CreditPack[] = [
  { id: "starter", name: "Starter", credits: 50, priceUsd: 10, stripePriceId: process.env.STRIPE_PRICE_STARTER },
  { id: "pro", name: "Pro", credits: 300, priceUsd: 50, stripePriceId: process.env.STRIPE_PRICE_PRO },
  { id: "scale", name: "Scale", credits: 1000, priceUsd: 150, stripePriceId: process.env.STRIPE_PRICE_SCALE },
]

/** Credits burned to kick off one supervised race. */
export const RUN_COST_CREDITS = 5

export const packById = (id: string) => CREDIT_PACKS.find((p) => p.id === id)

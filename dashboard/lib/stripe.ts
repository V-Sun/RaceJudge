import Stripe from "stripe"

/** Lazily-constructed server-side Stripe client. Built on first use (not at
 *  module load) so `next build` page-data collection doesn't instantiate it with
 *  an empty key. STRIPE_SECRET_KEY is server-only env. */
let _stripe: Stripe | null = null

export function getStripe(): Stripe {
  if (!_stripe) {
    const key = process.env.STRIPE_SECRET_KEY
    if (!key) throw new Error("STRIPE_SECRET_KEY is not set")
    _stripe = new Stripe(key)
  }
  return _stripe
}

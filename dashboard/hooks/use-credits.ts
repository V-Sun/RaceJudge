"use client"

import { useCallback, useEffect, useRef, useState } from "react"

const KEY = "rj_credits"
const DEFAULT_CREDITS = 10

/**
 * localStorage-backed credit wallet. A signed-in user starts with 10 credits the
 * first time the key is missing. `spend` is synchronous and returns whether the
 * charge went through (guards against overdraw). Pure client — safe for static export.
 */
export function useCredits() {
  const [credits, setCredits] = useState(0)
  const [ready, setReady] = useState(false)
  // Mirror of the live balance so `spend` can decide synchronously without
  // depending on the async `credits` state value.
  const balanceRef = useRef(0)

  const write = useCallback((n: number) => {
    balanceRef.current = n
    setCredits(n)
    try {
      localStorage.setItem(KEY, String(n))
    } catch {
      /* storage unavailable — keep in-memory only */
    }
  }, [])

  useEffect(() => {
    let initial = DEFAULT_CREDITS
    try {
      const raw = localStorage.getItem(KEY)
      if (raw == null) {
        localStorage.setItem(KEY, String(DEFAULT_CREDITS))
      } else {
        const parsed = Number(raw)
        initial = Number.isFinite(parsed) ? parsed : DEFAULT_CREDITS
      }
    } catch {
      /* storage unavailable */
    }
    balanceRef.current = initial
    setCredits(initial)
    setReady(true)
  }, [])

  const addCredits = useCallback(
    (n: number) => {
      if (n <= 0) return
      write(balanceRef.current + n)
    },
    [write],
  )

  const spend = useCallback(
    (n: number): boolean => {
      if (balanceRef.current < n) return false
      write(balanceRef.current - n)
      return true
    },
    [write],
  )

  return { credits, addCredits, spend, ready }
}

"use client"

import { useEffect } from "react"
import { useRouter } from "next/navigation"
import { isSignedIn } from "@/lib/auth"

// Default landing -> sign-in (or straight to the race if already signed in).
export default function Home() {
  const router = useRouter()
  useEffect(() => {
    router.replace(isSignedIn() ? "/race" : "/sign-in")
  }, [router])

  return (
    <main className="relative flex min-h-dvh items-center justify-center bg-background font-mono text-sm text-muted-foreground">
      <div className="rj-grid pointer-events-none absolute inset-0 opacity-60" aria-hidden />
      <span className="relative flex items-center gap-2">
        <span className="rj-pulse inline-block h-2 w-2 rounded-full bg-running" aria-hidden />
        Loading…
      </span>
    </main>
  )
}

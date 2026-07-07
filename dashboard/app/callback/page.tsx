"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { butterbase } from "@/lib/butterbase"

/** OAuth return target. Butterbase restores the session on load; once a user is
 *  present we forward into the app, otherwise back to sign-in with an error. */
export default function CallbackPage() {
  const router = useRouter()
  const [msg, setMsg] = useState("Completing sign-in…")

  useEffect(() => {
    let done = false
    const finish = (ok: boolean) => {
      if (done) return
      done = true
      router.replace(ok ? "/" : "/sign-in?error=oauth")
    }

    butterbase.auth
      .getUser()
      .then(({ data }) => {
        if (data) finish(true)
      })
      .catch(() => {})

    const { unsubscribe } = butterbase.onAuthStateChange((event) => {
      if (event === "SIGNED_IN" || event === "SESSION_RESTORED") finish(true)
      if (event === "SIGNED_OUT") {
        setMsg("Sign-in failed — redirecting…")
        finish(false)
      }
    })

    const t = setTimeout(() => finish(false), 8000)
    return () => {
      unsubscribe?.()
      clearTimeout(t)
    }
  }, [router])

  return (
    <main className="relative flex min-h-dvh items-center justify-center bg-background font-mono text-sm text-muted-foreground">
      <div className="rj-grid pointer-events-none absolute inset-0 opacity-60" aria-hidden />
      <div className="relative flex items-center gap-3">
        <span className="rj-pulse inline-block h-2 w-2 rounded-full bg-running" aria-hidden />
        {msg}
      </div>
    </main>
  )
}

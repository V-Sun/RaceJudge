"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { RaceDashboard } from "@/components/race/race-dashboard"
import { isSignedIn } from "@/lib/auth"

export default function RacePage() {
  const router = useRouter()
  const [ok, setOk] = useState(false)

  useEffect(() => {
    if (!isSignedIn()) router.replace("/sign-in")
    else setOk(true)
  }, [router])

  if (!ok) return null
  return <RaceDashboard />
}

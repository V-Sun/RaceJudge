"use client"

import { useEffect, useRef, useState } from "react"
import type { AgentState } from "@/lib/race-data"
import { ActionTicker } from "./action-ticker"

interface AgentLaneProps {
  agent: AgentState
  totalBudget: number
  isWinner: boolean
  phase: "idle" | "running" | "finished"
}

const ROLE_LABELS: Record<string, string> = {
  clean: "clean",
  thrasher: "thrasher",
  "rabbit-holer": "rabbit-holer",
}

export function AgentLane({ agent, totalBudget, isWinner, phase }: AgentLaneProps) {
  const cut = agent.status === "cut"
  const fillPct = Math.min((agent.spent_usd / totalBudget) * 100, 100)
  const progressPct = Math.round(agent.progress * 100)

  // Trigger the dramatic shake once, at the moment the agent flips to cut.
  const [justCut, setJustCut] = useState(false)
  const prevCut = useRef(false)
  useEffect(() => {
    if (cut && !prevCut.current) {
      setJustCut(true)
      const t = setTimeout(() => setJustCut(false), 500)
      prevCut.current = true
      return () => clearTimeout(t)
    }
    if (!cut) prevCut.current = false
  }, [cut])

  const reason = agent.decision?.action === "cut" ? agent.decision.reason : null

  return (
    <div
      className={[
        "relative flex-1 min-h-0 overflow-hidden rounded-md border bg-card px-4 py-3 transition-all duration-500",
        justCut ? "rj-shake" : "",
        cut ? "border-cut/40 opacity-55 saturate-50" : "border-border",
        isWinner ? "border-running/70 bg-running/[0.06]" : "",
      ].join(" ")}
    >
      {/* CUT stamp — flat, geometric, upright */}
      {cut && (
        <div className="pointer-events-none absolute right-5 top-1/2 z-20 -translate-y-1/2">
          <div className="rj-cut-mark flex items-center gap-2 border border-cut bg-cut/10 px-3 py-1.5 font-mono text-xl font-black uppercase tracking-[0.3em] text-cut">
            <span className="h-2 w-2 bg-cut" />
            Cut
          </div>
        </div>
      )}

      <div className="flex h-full flex-col gap-2">
        {/* Header row */}
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <StatusBadge cut={cut} idle={phase === "idle"} />
            <span className="font-mono text-sm font-semibold tracking-tight text-foreground">{agent.name}</span>
            <span
              className={[
                "rounded px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider",
                cut ? "bg-cut/15 text-cut/80" : "bg-muted text-muted-foreground",
              ].join(" ")}
            >
              {ROLE_LABELS[agent.role] ?? agent.role}
            </span>
            {isWinner && (
              <span className="rounded bg-running/20 px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-running">
                winner
              </span>
            )}
          </div>
          <div className="flex items-baseline gap-4">
            <span className="font-mono text-xs text-muted-foreground">
              {progressPct}
              <span className="text-muted-foreground/60">%</span>
            </span>
            <span className={["font-mono text-sm tabular-nums", cut ? "text-cut" : "text-foreground"].join(" ")}>
              ${agent.spent_usd.toFixed(3)}
            </span>
          </div>
        </div>

        {/* Spend meter */}
        <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-muted/70">
          <div
            className={[
              "absolute inset-y-0 left-0 rounded-full transition-[width] duration-300 ease-linear",
              cut ? "bg-cut" : "bg-running",
            ].join(" ")}
            style={{ width: `${fillPct}%` }}
          >
            {!cut && phase === "running" && (
              <div className="absolute right-0 top-0 h-full w-8 bg-gradient-to-l from-running-foreground/30 to-transparent" />
            )}
          </div>
          {/* progress marker (task completion vs spend) */}
          <div
            className="absolute inset-y-0 w-px bg-foreground/40"
            style={{ left: `${Math.min(agent.progress * 100, 100)}%` }}
            aria-hidden
          />
        </div>

        {/* Ticker + reason */}
        <div className="min-h-0 flex-1 overflow-hidden pt-0.5">
          <ActionTicker actions={agent.recent_actions} cut={cut} />
        </div>

        {reason && (
          <div className="flex items-center gap-2 border-t border-cut/20 pt-1.5 font-mono text-xs text-cut">
            <span className="text-cut/70">reason:</span>
            <span className="truncate">{reason}</span>
          </div>
        )}
      </div>
    </div>
  )
}

function StatusBadge({ cut, idle }: { cut: boolean; idle: boolean }) {
  if (cut) {
    return (
      <span className="flex items-center gap-1.5 rounded-full bg-cut/15 px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-cut">
        <span className="h-1.5 w-1.5 rounded-full bg-cut" />
        cut
      </span>
    )
  }
  return (
    <span className="flex items-center gap-1.5 rounded-full bg-running/15 px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-running">
      <span className={["h-1.5 w-1.5 rounded-full bg-running", idle ? "" : "rj-pulse"].join(" ")} />
      {idle ? "ready" : "running"}
    </span>
  )
}

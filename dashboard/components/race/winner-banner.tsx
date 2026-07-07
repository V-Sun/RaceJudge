"use client"

import type { AgentState } from "@/lib/race-data"

interface WinnerBannerProps {
  winner: AgentState
  savedPct: number
  totalBudget: number
  budgetRemaining: number
}

export function WinnerBanner({ winner, savedPct, totalBudget, budgetRemaining }: WinnerBannerProps) {
  return (
    <div className="rj-rise pointer-events-none absolute inset-x-0 bottom-0 z-30 px-4 pb-4">
      <div className="pointer-events-auto relative flex flex-wrap items-center justify-between gap-4 overflow-hidden rounded-md border border-running/50 bg-card px-6 py-4">
        <div className="pointer-events-none absolute inset-y-0 left-0 w-1 bg-running" aria-hidden />
        <div className="rj-grid pointer-events-none absolute inset-0 opacity-40" aria-hidden />

        <div className="relative flex items-center gap-4">
          <div className="flex h-11 w-11 items-center justify-center rounded-[3px] border border-running/40 bg-running/15 font-mono text-lg font-black text-running">
            ✓
          </div>
          <div className="flex flex-col">
            <span className="font-mono text-[10px] uppercase tracking-widest text-running">Race complete</span>
            <span className="font-sans text-lg font-bold tracking-tight text-foreground">
              {winner.name} finished clean — bug fixed, suite green
            </span>
          </div>
        </div>

        <div className="relative flex items-center gap-8">
          <div className="hidden flex-col items-end sm:flex">
            <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Budget left</span>
            <span className="font-mono text-xl font-bold tabular-nums text-budget">${budgetRemaining.toFixed(3)}</span>
          </div>
          <div className="h-10 w-px bg-border" />
          <div className="flex flex-col items-end">
            <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Budget saved</span>
            <span className="font-mono text-4xl font-black leading-none tabular-nums text-running">{savedPct}%</span>
          </div>
        </div>
      </div>
    </div>
  )
}

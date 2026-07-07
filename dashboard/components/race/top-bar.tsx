"use client"

import { useEffect, useState } from "react"
import { TASKS } from "@/lib/race-data"
import type { RacePhase } from "@/hooks/use-race-engine"
import { getUser } from "@/lib/auth"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

const LIVE = process.env.NEXT_PUBLIC_LIVE_URL

interface TaskOption {
  id: string
  name: string
}

interface TopBarProps {
  taskId: string
  onSelectTask: (id: string) => void
  budgetRemaining: number
  totalBudget: number
  checkpoint: number
  phase: RacePhase
  onStart: () => void
  onReset: () => void
  /** Live mode: number of racing agents (2–6). */
  agentCount: number
  onAgentCountChange: (n: number) => void
  /** Credit wallet — shared with the dashboard so the pill stays in sync. */
  credits: number
  addCredits: (n: number) => void
}

// Normalise whatever `${LIVE}/tasks` returns into { id, name }[].
function normalizeTasks(data: unknown): TaskOption[] {
  if (!Array.isArray(data)) return []
  return data.map((t, i) => {
    if (typeof t === "string") return { id: t, name: t }
    const o = t as Record<string, unknown>
    const id = String(o.id ?? o.task ?? o.slug ?? i)
    return { id, name: String(o.name ?? o.title ?? id) }
  })
}

export function TopBar({
  taskId,
  onSelectTask,
  budgetRemaining,
  totalBudget,
  checkpoint,
  phase,
  onStart,
  onReset,
  agentCount,
  onAgentCountChange,
  credits,
  addCredits,
}: TopBarProps) {
  const drainedPct = ((totalBudget - budgetRemaining) / totalBudget) * 100

  const [liveTasks, setLiveTasks] = useState<TaskOption[] | null>(null)
  const [buyOpen, setBuyOpen] = useState(false)

  // Populate the task select from the live backend when configured.
  useEffect(() => {
    if (!LIVE) return
    let cancelled = false
    fetch(`${LIVE}/tasks`)
      .then((r) => r.json())
      .then((data) => {
        if (cancelled) return
        const list = normalizeTasks(data)
        setLiveTasks(list)
        if (list.length && !list.some((t) => t.id === taskId)) onSelectTask(list[0].id)
      })
      .catch(() => {
        /* live backend unreachable — leave the select empty */
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const taskOptions: TaskOption[] = LIVE ? (liveTasks ?? []) : TASKS
  const running = phase === "running"

  return (
    <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border bg-card/40 px-6 py-3">
      <div className="flex min-w-0 items-center gap-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-[3px] border border-running/40 bg-running/10">
            <svg
              width="18"
              height="18"
              viewBox="0 0 18 18"
              fill="none"
              aria-hidden
              className="text-running"
            >
              <rect x="2" y="3.5" width="14" height="2" fill="currentColor" />
              <rect x="2" y="8" width="9" height="2" fill="currentColor" opacity="0.7" />
              <rect x="2" y="12.5" width="5" height="2" fill="currentColor" opacity="0.45" />
              <rect x="15" y="2.5" width="1.5" height="13" fill="currentColor" />
            </svg>
          </div>
          <span className="font-mono text-sm font-bold tracking-tight text-foreground">
            RaceJudge
            <span className="ml-1 text-muted-foreground/70">
              / {LIVE ? "live control" : "mission control"}
            </span>
          </span>
        </div>

        <div className="hidden h-8 w-px bg-border sm:block" />

        <div className="relative min-w-0">
          <select
            aria-label="Select task"
            value={taskId}
            onChange={(e) => onSelectTask(e.target.value)}
            disabled={running}
            className="max-w-[42vw] cursor-pointer truncate rounded-md border border-border bg-secondary py-1.5 pl-3 pr-8 font-mono text-xs text-foreground outline-none transition-colors hover:border-running/50 focus:border-running disabled:cursor-not-allowed disabled:opacity-60 sm:text-sm"
          >
            {taskOptions.length === 0 && <option value="">{LIVE ? "loading tasks…" : "—"}</option>}
            {taskOptions.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 font-mono text-xs text-muted-foreground">
            ▾
          </span>
        </div>

        {/* Live-only: how many agents race the task */}
        {LIVE && (
          <div className="relative">
            <select
              aria-label="Agent count"
              value={agentCount}
              onChange={(e) => onAgentCountChange(Number(e.target.value))}
              disabled={running}
              className="cursor-pointer rounded-md border border-border bg-secondary py-1.5 pl-3 pr-7 font-mono text-xs text-foreground outline-none transition-colors hover:border-running/50 focus:border-running disabled:cursor-not-allowed disabled:opacity-60 sm:text-sm"
            >
              {[2, 3, 4, 5, 6].map((n) => (
                <option key={n} value={n}>
                  {n} agents
                </option>
              ))}
            </select>
            <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 font-mono text-xs text-muted-foreground">
              ▾
            </span>
          </div>
        )}
      </div>

      <div className="flex items-center gap-6">
        {/* Credits */}
        <div className="flex items-center gap-2">
          <span
            className={cn(
              "rounded-md border px-2.5 py-1.5 font-mono text-xs font-semibold tabular-nums",
              credits > 0
                ? "border-running/40 bg-running/10 text-running"
                : "border-destructive/40 bg-destructive/10 text-destructive",
            )}
          >
            ⛃ {credits} credits
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setBuyOpen(true)}
            className="font-mono"
          >
            Buy credits
          </Button>
        </div>

        <div className="hidden h-8 w-px bg-border sm:block" />

        {/* Budget figure */}
        <div className="flex flex-col items-end">
          <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
            Total budget · cp{checkpoint}
          </span>
          <div className="flex items-baseline gap-2">
            <span className="font-mono text-3xl font-black tabular-nums tracking-tight text-budget">
              ${budgetRemaining.toFixed(3)}
            </span>
            <span className="font-mono text-xs text-muted-foreground">/ ${totalBudget.toFixed(2)}</span>
          </div>
          <div className="mt-1 h-1 w-44 overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-budget/80 transition-[width] duration-300 ease-linear"
              style={{ width: `${Math.min(drainedPct, 100)}%` }}
            />
          </div>
        </div>

        {phase === "finished" ? (
          <Button onClick={onReset} variant="secondary" className="font-mono text-sm font-semibold">
            Reset
          </Button>
        ) : (
          <Button
            onClick={onStart}
            disabled={running}
            className="bg-running font-mono text-sm font-semibold text-running-foreground hover:bg-running/90 disabled:opacity-60"
          >
            {running ? "Racing…" : LIVE ? "Start Live Race" : "Start Race"}
          </Button>
        )}
      </div>

      {buyOpen && <BuyCreditsModal onClose={() => setBuyOpen(false)} addCredits={addCredits} />}
    </header>
  )
}

const PRICE_PER_CREDIT = 1.0

function BuyCreditsModal({
  onClose,
  addCredits,
}: {
  onClose: () => void
  addCredits: (n: number) => void
}) {
  const [qty, setQty] = useState(10)
  const [busy, setBusy] = useState(false)
  const total = Math.max(0, qty) * PRICE_PER_CREDIT

  async function buy() {
    if (qty <= 0 || busy) return
    setBusy(true)
    try {
      const user = getUser()
      const res = await fetch("/api/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ packId: "custom", credits: qty, userId: user?.id }),
      })
      if (res.ok) {
        const data = await res.json().catch(() => null)
        if (data?.url) {
          window.location.href = data.url
          return
        }
      }
      throw new Error("no checkout url")
    } catch {
      // Static deploy has no /api — grant the credits locally (demo mode).
      addCredits(qty)
      onClose()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 p-4 backdrop-blur-sm"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Buy credits"
    >
      <div
        className="rj-rise relative w-full max-w-sm overflow-hidden rounded-md border border-running/50 bg-card"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="pointer-events-none absolute inset-y-0 left-0 w-1 bg-running" aria-hidden />
        <div className="rj-grid pointer-events-none absolute inset-0 opacity-40" aria-hidden />

        <div className="relative flex flex-col gap-5 px-6 py-5">
          <div className="flex items-start justify-between gap-4">
            <div className="flex flex-col">
              <span className="font-mono text-[10px] uppercase tracking-widest text-running">Wallet</span>
              <h2 className="font-sans text-lg font-bold tracking-tight text-foreground">Buy credits</h2>
            </div>
            <button
              onClick={onClose}
              aria-label="Close"
              className="font-mono text-sm text-muted-foreground transition-colors hover:text-foreground"
            >
              ✕
            </button>
          </div>

          <div className="flex flex-col gap-2">
            <label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
              Quantity · $1.00 each
            </label>
            <div className="flex items-center gap-2">
              <button
                onClick={() => setQty((q) => Math.max(1, q - 1))}
                className="h-9 w-9 rounded-md border border-border bg-secondary font-mono text-foreground transition-colors hover:border-running/50"
                aria-label="Decrease"
              >
                −
              </button>
              <input
                type="number"
                min={1}
                value={qty}
                onChange={(e) => setQty(Math.max(1, Math.floor(Number(e.target.value) || 0)))}
                className="h-9 w-full rounded-md border border-border bg-secondary px-3 text-center font-mono text-sm tabular-nums text-foreground outline-none focus:border-running"
              />
              <button
                onClick={() => setQty((q) => q + 1)}
                className="h-9 w-9 rounded-md border border-border bg-secondary font-mono text-foreground transition-colors hover:border-running/50"
                aria-label="Increase"
              >
                +
              </button>
            </div>
          </div>

          <div className="flex items-baseline justify-between border-t border-border pt-4">
            <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Total</span>
            <span className="font-mono text-2xl font-black tabular-nums text-budget">${total.toFixed(2)}</span>
          </div>

          <Button
            onClick={buy}
            disabled={busy || qty <= 0}
            className="w-full bg-running font-mono text-sm font-semibold text-running-foreground hover:bg-running/90 disabled:opacity-60"
          >
            {busy ? "Processing…" : `Buy ${qty} credit${qty === 1 ? "" : "s"}`}
          </Button>
        </div>
      </div>
    </div>
  )
}

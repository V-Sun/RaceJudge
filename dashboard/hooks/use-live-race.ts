"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { AgentState, DecisionAction } from "@/lib/race-data"
import type { EvidenceLine, RaceState } from "@/hooks/use-race-engine"

const LIVE = process.env.NEXT_PUBLIC_LIVE_URL

/** Notional wallet for the live budget meter (the stream reports token spend). */
export const LIVE_BUDGET = 5.0

const IDLE: RaceState = {
  phase: "idle",
  checkpoint: 0,
  budgetRemaining: LIVE_BUDGET,
  agents: [],
  evidence: [],
  winner: null,
}

function agentName(i: number, given?: string) {
  return given ?? `Agent ${String.fromCharCode(65 + i)}`
}

function budgetFrom(agents: AgentState[]) {
  const spent = agents.reduce((sum, a) => sum + a.spent_usd, 0)
  return Math.max(0, LIVE_BUDGET - spent)
}

/**
 * Live race driver. Opens an SSE stream at `${LIVE}/race?...` and folds the
 * streamed events into the same RaceState shape the dashboard already renders,
 * so AgentLane / EvidenceLog / WinnerBanner work unchanged.
 *
 * Handles both SSE flavours: named events (`event: step`) and default `message`
 * events whose JSON payload carries a `type` field.
 */
export function useLiveRace() {
  const [state, setState] = useState<RaceState>(IDLE)
  const esRef = useRef<EventSource | null>(null)

  const close = useCallback(() => {
    esRef.current?.close()
    esRef.current = null
  }, [])

  const reset = useCallback(() => {
    close()
    setState(IDLE)
  }, [close])

  // Tear the stream down if the component unmounts mid-race.
  useEffect(() => close, [close])

  const start = useCallback(
    (taskId: string, agents: number) => {
      close()
      setState({ ...IDLE, phase: "running" })

      const url = `${LIVE}/race?task=${encodeURIComponent(taskId)}&agents=${agents}`
      const es = new EventSource(url)
      esRef.current = es

      const handle = (rawType: string, data: string) => {
        let msg: Record<string, unknown>
        try {
          msg = JSON.parse(data)
        } catch {
          return
        }
        const type = rawType && rawType !== "message" ? rawType : (msg.type as string)
        const agentId = String(msg.agent ?? msg.id ?? msg.agentId ?? "")

        setState((prev) => {
          switch (type) {
            case "start": {
              const defs: Record<string, unknown>[] = Array.isArray(msg.agents)
                ? (msg.agents as Record<string, unknown>[])
                : Array.from({ length: agents }, () => ({}))
              const list: AgentState[] = defs.map((d, i) => ({
                id: String(d.id ?? `agent-${i}`),
                name: agentName(i, d.name as string | undefined),
                role: (d.role as string) ?? (msg.role as string) ?? "agent",
                status: "running",
                spent_usd: 0,
                progress: 0,
                recent_actions: [],
              }))
              return {
                phase: "running",
                checkpoint: 0,
                budgetRemaining: LIVE_BUDGET,
                agents: list,
                evidence: [],
                winner: null,
              }
            }
            case "step": {
              const step = Number(msg.step ?? 0)
              const passed = Boolean(msg.passed)
              const detail = (msg.detail as string) ?? "working…"
              const nextAgents = prev.agents.map((a) =>
                a.id === agentId
                  ? {
                      ...a,
                      recent_actions: [`step ${step}: ${passed ? "tests pass" : detail}`],
                      progress: passed ? 1.0 : Math.min(0.15 * step, 0.6),
                      spent_usd: Number(msg.tokens ?? 0) / 1000,
                    }
                  : a,
              )
              return {
                ...prev,
                checkpoint: Number.isFinite(step) ? step : prev.checkpoint,
                agents: nextAgents,
                budgetRemaining: budgetFrom(nextAgents),
              }
            }
            case "verdict": {
              const action = ((msg.action as string) ?? "keep") as DecisionAction
              const target = prev.agents.find((a) => a.id === agentId)
              const nextAgents = prev.agents.map((a) =>
                a.id === agentId && action === "cut" ? { ...a, status: "cut" as const } : a,
              )
              const line: EvidenceLine = {
                id: `v-${agentId}-${prev.evidence.length}`,
                checkpoint: Number(msg.checkpoint ?? prev.checkpoint),
                agentName: target?.name ?? agentId,
                action,
                detail: (msg.reason as string) ?? "",
              }
              return { ...prev, agents: nextAgents, evidence: [...prev.evidence, line] }
            }
            case "finished": {
              close()
              const winner = prev.agents.find((a) => a.id === String(msg.winner)) ?? null
              return { ...prev, phase: "finished", winner }
            }
            default:
              return prev
          }
        })
      }

      es.onmessage = (e) => handle("message", e.data)
      ;(["start", "step", "verdict", "finished"] as const).forEach((t) =>
        es.addEventListener(t, (e) => handle(t, (e as MessageEvent).data)),
      )
      es.onerror = () => {
        // Stream dropped (or ended without a close): stop reconnect attempts and
        // freeze on whatever we have rather than spinning forever.
        close()
        setState((prev) => (prev.phase === "running" ? { ...prev, phase: "finished" } : prev))
      }
    },
    [close],
  )

  return { state, start, reset }
}

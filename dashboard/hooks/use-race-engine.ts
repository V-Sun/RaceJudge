"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { AgentState, Checkpoint, Decision, RaceTask } from "@/lib/race-data"

export interface EvidenceLine {
  id: string
  checkpoint: number
  agentName: string
  action: Decision["action"]
  detail: string
}

export type RacePhase = "idle" | "running" | "finished"

export interface RaceState {
  phase: RacePhase
  checkpoint: number
  budgetRemaining: number
  agents: AgentState[]
  evidence: EvidenceLine[]
  winner: AgentState | null
}

const SEGMENT_MS = 5800 // time to travel between two checkpoints (~35s over 6)

function lerp(a: number, b: number, t: number) {
  return a + (b - a) * t
}

// Ease so numbers settle nicely near each checkpoint.
function easeInOut(t: number) {
  return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2
}

function detailFor(agent: AgentState, decision: Decision): string {
  // Role-agnostic: surface the supervisor's own reason plus the live progress.
  const p = `progress=${agent.progress.toFixed(2)}`
  return `${p} · ${decision.reason}`
}

export function useRaceEngine(task: RaceTask) {
  const checkpoints = task.checkpoints
  const [state, setState] = useState<RaceState>(() => buildIdle(task))
  const rafRef = useRef<number | null>(null)
  const startRef = useRef<number>(0)
  const emittedRef = useRef<Set<number>>(new Set())

  const reset = useCallback(() => {
    if (rafRef.current) cancelAnimationFrame(rafRef.current)
    emittedRef.current = new Set()
    setState(buildIdle(task))
  }, [task])

  useEffect(() => {
    reset()
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current)
    }
  }, [reset])

  const start = useCallback(() => {
    if (rafRef.current) cancelAnimationFrame(rafRef.current)
    emittedRef.current = new Set()
    // Emit evidence for the very first checkpoint immediately.
    const evidence: EvidenceLine[] = []
    collectEvidence(checkpoints[0], emittedRef.current, evidence)
    startRef.current = performance.now()

    setState({
      phase: "running",
      checkpoint: checkpoints[0].checkpoint,
      budgetRemaining: checkpoints[0].budget_remaining,
      agents: checkpoints[0].agents,
      evidence,
      winner: null,
    })

    const totalSegments = checkpoints.length - 1

    const tick = (now: number) => {
      const elapsed = now - startRef.current
      const rawSeg = elapsed / SEGMENT_MS
      const segIndex = Math.min(Math.floor(rawSeg), totalSegments - 1)
      const localT = Math.min(rawSeg - segIndex, 1)

      const from = checkpoints[segIndex]
      const to = checkpoints[Math.min(segIndex + 1, totalSegments)]
      const eased = easeInOut(localT)

      const agents: AgentState[] = from.agents.map((fa, i) => {
        const ta = to.agents[i]
        // Once cut, values freeze at the cut checkpoint (data already frozen).
        const targetIsCut = ta.status === "cut"
        return {
          ...ta,
          status: targetIsCut ? "cut" : fa.status,
          spent_usd: lerp(fa.spent_usd, ta.spent_usd, eased),
          progress: lerp(fa.progress, ta.progress, eased),
          // Show the "to" checkpoint's actions once we are past the midpoint.
          recent_actions: localT > 0.45 ? ta.recent_actions : fa.recent_actions,
        }
      })

      const budgetRemaining = lerp(from.budget_remaining, to.budget_remaining, eased)

      // Emit evidence when we cross ~55% toward a not-yet-emitted checkpoint.
      let newEvidence: EvidenceLine[] | null = null
      if (localT > 0.55 && !emittedRef.current.has(to.checkpoint)) {
        const collected: EvidenceLine[] = []
        collectEvidence(to, emittedRef.current, collected)
        if (collected.length) newEvidence = collected
      }

      const finished = elapsed >= SEGMENT_MS * totalSegments

      setState((prev) => {
        const evidence = newEvidence ? [...prev.evidence, ...newEvidence] : prev.evidence
        if (finished) {
          const last = checkpoints[checkpoints.length - 1]
          const winner = last.agents.find((a) => a.status === "running" && a.progress >= 0.999) ?? null
          return {
            phase: "finished",
            checkpoint: last.checkpoint,
            budgetRemaining: last.budget_remaining,
            agents: last.agents,
            evidence,
            winner,
          }
        }
        return {
          phase: "running",
          checkpoint: to.checkpoint,
          budgetRemaining,
          agents,
          evidence,
          winner: null,
        }
      })

      if (!finished) {
        rafRef.current = requestAnimationFrame(tick)
      }
    }

    rafRef.current = requestAnimationFrame(tick)
  }, [checkpoints])

  return { state, start, reset }
}

function collectEvidence(cp: Checkpoint, emitted: Set<number>, out: EvidenceLine[]) {
  if (emitted.has(cp.checkpoint)) return
  emitted.add(cp.checkpoint)
  cp.agents.forEach((agent) => {
    if (!agent.decision) return
    out.push({
      id: `cp${cp.checkpoint}-${agent.id}`,
      checkpoint: cp.checkpoint,
      agentName: agent.name,
      action: agent.decision.action,
      detail: detailFor(agent, agent.decision),
    })
  })
}

function buildIdle(task: RaceTask): RaceState {
  const first = task.checkpoints[0]
  return {
    phase: "idle",
    checkpoint: 0,
    budgetRemaining: task.totalBudget,
    agents: first.agents.map((a) => ({
      ...a,
      status: "running",
      spent_usd: 0,
      progress: 0,
      recent_actions: ["awaiting start…"],
      decision: undefined,
    })),
    evidence: [],
    winner: null,
  }
}

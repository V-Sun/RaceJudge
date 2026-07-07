"use client"

import { useCallback, useMemo, useState } from "react"
import { TASKS } from "@/lib/race-data"
import { useRaceEngine } from "@/hooks/use-race-engine"
import { useLiveRace, LIVE_BUDGET } from "@/hooks/use-live-race"
import { useCredits } from "@/hooks/use-credits"
import { RUN_COST_CREDITS } from "@/lib/credit-packs"
import { TopBar } from "./top-bar"
import { AgentLane } from "./agent-lane"
import { EvidenceLog } from "./evidence-log"
import { WinnerBanner } from "./winner-banner"

const LIVE = process.env.NEXT_PUBLIC_LIVE_URL

export function RaceDashboard() {
  const live = Boolean(LIVE)

  const [taskId, setTaskId] = useState(TASKS[0].id)
  const [agentCount, setAgentCount] = useState(3)
  const [notice, setNotice] = useState<string | null>(null)

  const { credits, addCredits, spend } = useCredits()

  // Both engines are instantiated (hooks can't be conditional); only the active
  // one is ever driven. The demo engine needs a task with checkpoints.
  const demoTask = useMemo(() => TASKS.find((t) => t.id === taskId) ?? TASKS[0], [taskId])
  const demo = useRaceEngine(demoTask)
  const liveRace = useLiveRace()

  const engine = live ? liveRace : demo
  const { state } = engine
  const totalBudget = live ? LIVE_BUDGET : demoTask.totalBudget

  const handleStart = useCallback(() => {
    setNotice(null)
    if (!live) {
      demo.start()
      return
    }
    if (!taskId) {
      setNotice("Pick a task to race.")
      return
    }
    // Charge the wallet up front; refuse to start if it can't cover the run.
    if (!spend(RUN_COST_CREDITS)) {
      setNotice(`Not enough credits — a live race costs ${RUN_COST_CREDITS}. Buy more to start.`)
      return
    }
    liveRace.start(taskId, agentCount)
  }, [live, taskId, agentCount, demo, liveRace, spend])

  const savedPct =
    state.winner != null
      ? live
        ? Math.round((state.budgetRemaining / totalBudget) * 100)
        : demoTask.savedPct
      : 0

  return (
    <main className="rj-grid relative flex h-screen flex-col overflow-hidden bg-background">
      <TopBar
        taskId={taskId}
        onSelectTask={setTaskId}
        budgetRemaining={state.budgetRemaining}
        totalBudget={totalBudget}
        checkpoint={state.checkpoint}
        phase={state.phase}
        onStart={handleStart}
        onReset={engine.reset}
        agentCount={agentCount}
        onAgentCountChange={setAgentCount}
        credits={credits}
        addCredits={addCredits}
      />

      {notice && (
        <div className="border-b border-destructive/30 bg-destructive/10 px-6 py-2 font-mono text-xs text-destructive">
          {notice}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 p-4 lg:grid-cols-[1fr_380px]">
        {/* Agent lanes */}
        <section className="flex min-h-0 flex-col gap-3" aria-label="Agent lanes">
          {state.agents.length === 0 && (
            <div className="flex flex-1 items-center justify-center rounded-md border border-dashed border-border font-mono text-xs text-muted-foreground/70">
              {live ? "start a live race to spawn agents…" : "no agents"}
            </div>
          )}
          {state.agents.map((agent) => (
            <AgentLane
              key={agent.id}
              agent={agent}
              totalBudget={totalBudget}
              phase={state.phase}
              isWinner={state.winner?.id === agent.id}
            />
          ))}
        </section>

        {/* Evidence log */}
        <EvidenceLog lines={state.evidence} />
      </div>

      {state.phase === "finished" && state.winner && (
        <WinnerBanner
          winner={state.winner}
          savedPct={savedPct}
          totalBudget={totalBudget}
          budgetRemaining={state.budgetRemaining}
        />
      )}
    </main>
  )
}

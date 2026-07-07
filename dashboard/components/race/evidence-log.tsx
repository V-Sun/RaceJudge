"use client"

import { useEffect, useRef } from "react"
import type { EvidenceLine } from "@/hooks/use-race-engine"

interface EvidenceLogProps {
  lines: EvidenceLine[]
}

const ACTION_STYLE: Record<EvidenceLine["action"], string> = {
  keep: "text-running",
  cut: "text-cut",
  throttle: "text-budget",
}

export function EvidenceLog({ lines }: EvidenceLogProps) {
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" })
  }, [lines.length])

  return (
    <aside className="rj-scanlines flex min-h-0 flex-col overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-running rj-pulse" />
          <h2 className="font-mono text-xs font-semibold uppercase tracking-widest text-foreground">Evidence Log</h2>
        </div>
        <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">supervisor</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3 font-mono text-xs leading-relaxed">
        {lines.length === 0 && (
          <p className="text-muted-foreground/60">$ waiting for first checkpoint…</p>
        )}
        <div className="flex flex-col gap-1.5">
          {lines.map((line) => (
            <div key={line.id} className="rj-line-in flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-muted-foreground/70">cp{line.checkpoint}</span>
              <span className="text-muted-foreground/50">·</span>
              <span className="text-foreground/90">{line.agentName}</span>
              <span className="text-muted-foreground/50">·</span>
              <span className={`font-bold uppercase ${ACTION_STYLE[line.action]}`}>{line.action}</span>
              <span className="text-muted-foreground/50">·</span>
              <span className="text-muted-foreground">{line.detail}</span>
            </div>
          ))}
          <div ref={endRef} />
        </div>
      </div>
    </aside>
  )
}

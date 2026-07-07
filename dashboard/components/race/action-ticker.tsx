"use client"

interface ActionTickerProps {
  actions: string[]
  cut: boolean
}

export function ActionTicker({ actions, cut }: ActionTickerProps) {
  // Show the most recent handful, newest first.
  const visible = actions.slice(-4).reverse()

  return (
    <div className="flex flex-col gap-1 overflow-hidden font-mono text-xs leading-relaxed">
      {visible.map((action, i) => {
        const offTask =
          action.includes("unrelated") ||
          action.includes("ode.py") ||
          action.includes("geometry") ||
          action.includes("matrices")
        const revert = action.includes("revert")
        return (
          <div
            key={`${action}-${i}`}
            className="rj-line-in flex items-center gap-2 truncate"
            style={{ opacity: i === 0 ? 1 : 0.42 - i * 0.06 }}
          >
            <span className={cut ? "text-cut" : "text-muted-foreground"}>{i === 0 ? "▸" : "·"}</span>
            <span
              className={
                offTask
                  ? "text-cut/90"
                  : revert
                    ? "text-budget/90"
                    : cut
                      ? "text-muted-foreground"
                      : "text-foreground/85"
              }
            >
              {action}
            </span>
          </div>
        )
      })}
    </div>
  )
}

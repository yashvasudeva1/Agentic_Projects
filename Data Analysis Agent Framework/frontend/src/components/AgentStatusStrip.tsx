import React from 'react'
import { Check, ChevronRight, Loader2, RotateCcw } from 'lucide-react'
import type { NodeName, NodeTrace } from '../types/dashboard'

const STAGES: { key: NodeName; label: string }[] = [
  { key: 'profiler', label: 'Profile' },
  { key: 'planner', label: 'Plan' },
  { key: 'analytics', label: 'Analyze' },
  { key: 'verifier', label: 'Verify' },
  { key: 'viz_spec', label: 'Visualize' },
  { key: 'narrative', label: 'Summarize' },
]

interface AgentStatusStripProps {
  currentNode: NodeName | null
  completedNodes: NodeName[]
  retryCount: number
  isRunning: boolean
  nodeTraces?: NodeTrace[]
}

export const AgentStatusStrip: React.FC<AgentStatusStripProps> = ({
  currentNode,
  completedNodes,
  retryCount,
  isRunning,
  nodeTraces = [],
}) => {
  const latencyByNode = new Map<NodeName, number>()
  for (const t of nodeTraces) {
    latencyByNode.set(t.node, t.latency_ms)
  }

  return (
    <div className="border-b border-slate-200 bg-slate-50">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:px-6">
        <ol className="flex flex-wrap items-center gap-1 text-xs">
          {STAGES.map((stage, idx) => {
            const isActive = isRunning && currentNode === stage.key
            const isDone = completedNodes.includes(stage.key) && !isActive
            const latency = latencyByNode.get(stage.key)

            return (
              <React.Fragment key={stage.key}>
                <li
                  className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition-colors duration-150 ${
                    isActive
                      ? 'border border-blue-800 bg-blue-50 text-blue-900'
                      : isDone
                        ? 'border border-emerald-200 bg-white text-slate-900'
                        : 'border border-transparent text-slate-400'
                  }`}
                >
                  {isActive ? (
                    <Loader2 className="h-3 w-3 animate-spin text-blue-800" />
                  ) : isDone ? (
                    <Check className="h-3 w-3 text-emerald-700" />
                  ) : (
                    <span className="h-1.5 w-1.5 rounded-full bg-slate-300" />
                  )}
                  <span>{stage.label}</span>
                  {latency !== undefined && isDone && (
                    <span className="font-mono text-[11px] tabular-nums text-slate-400">
                      {latency.toFixed(0)}ms
                    </span>
                  )}
                </li>
                {idx < STAGES.length - 1 && (
                  <ChevronRight className="h-3.5 w-3.5 text-slate-300" aria-hidden="true" />
                )}
              </React.Fragment>
            )
          })}
        </ol>

        {retryCount > 0 && (
          <span className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
            <RotateCcw className="h-3 w-3" />
            Verifier retries: {retryCount}/2
          </span>
        )}
      </div>
    </div>
  )
}

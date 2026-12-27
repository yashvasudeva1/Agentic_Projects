import React, { useState } from 'react'
import { AlertTriangle, Code2, Maximize2, Minimize2, Table2, XCircle } from 'lucide-react'
import type { ChartWidget } from '../types/dashboard'
import { ChartRenderer } from './ChartRenderer'

const MAX_TABLE_ROWS = 200

type Cell = string | number | null | undefined
type Trace = {
  type?: string
  orientation?: string
  name?: string
  x?: Cell[]
  y?: Cell[]
  z?: Cell[][]
}

/** The plotted values as rows, so no chart is readable only through colour or hover. */
function toTable(chart: ChartWidget): { head: string[]; rows: Cell[][] } {
  const traces = (chart.spec_json?.data ?? []) as Trace[]
  const layout = (chart.spec_json?.layout ?? {}) as Record<string, { title?: { text?: string } }>
  const xTitle = layout.xaxis?.title?.text
  const yTitle = layout.yaxis?.title?.text
  const first = traces[0]
  if (!first) return { head: [], rows: [] }

  if (first.type === 'heatmap') {
    return {
      head: ['', ...(first.x ?? []).map(String)],
      rows: (first.y ?? []).map((label, i) => [label, ...(first.z?.[i] ?? [])]),
    }
  }
  if (first.orientation === 'h') {
    return {
      head: ['Group', xTitle || 'Value'],
      rows: (first.y ?? []).map((label, i) => [label, first.x?.[i]]),
    }
  }
  if (!first.x) {
    return { head: [yTitle || first.name || 'Value'], rows: (first.y ?? []).map((v) => [v]) }
  }
  return {
    head: [
      xTitle || 'X',
      ...(traces.length === 1 ? [yTitle || first.name || 'Value'] : traces.map((t) => t.name ?? 'Value')),
    ],
    rows: first.x.map((x, i) => [x, ...traces.map((t) => t.y?.[i])]),
  }
}

const formatCell = (v: Cell) =>
  v === null || v === undefined
    ? '–'
    : typeof v === 'number'
      ? v.toLocaleString(undefined, { maximumFractionDigits: 3 })
      : v

interface ChartCardProps {
  chart: ChartWidget
  onInspect: () => void
}

const buttonClass =
  'inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 aria-pressed:border-blue-800 aria-pressed:bg-blue-50 aria-pressed:text-blue-900'

export const ChartCard: React.FC<ChartCardProps> = ({ chart, onInspect }) => {
  const [asTable, setAsTable] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const ready = chart.status === 'ok' && !!chart.spec_json
  const height = expanded ? 480 : 310
  const table = asTable && ready ? toTable(chart) : null

  return (
    <article
      aria-label={chart.title}
      className={`flex min-w-0 flex-col rounded-md border border-slate-200 bg-white ${expanded ? 'lg:col-span-2' : ''}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2 px-4 pt-3">
        <div className="min-w-0 flex-1 basis-60">
          <h3 className="text-sm font-semibold text-slate-900 [overflow-wrap:anywhere]">{chart.title}</h3>
          {chart.description && <p className="mt-0.5 text-xs text-slate-500">{chart.description}</p>}
          {chart.verification_status === 'warning' && (
            <p className="mt-1 inline-flex items-center gap-1 text-xs text-amber-800">
              <AlertTriangle className="h-3.5 w-3.5" /> Has a data warning; see View query
            </p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {ready && (
            <>
              <button type="button" className={buttonClass} aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
                <Table2 className="h-3.5 w-3.5" /> Table
              </button>
              <button
                type="button"
                className={`${buttonClass} hidden lg:inline-flex`}
                aria-label={expanded ? 'Shrink chart' : 'Expand chart'}
                title={expanded ? 'Shrink chart' : 'Expand chart'}
                onClick={() => setExpanded((v) => !v)}
              >
                {expanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
              </button>
            </>
          )}
          <button type="button" className={buttonClass} onClick={onInspect}>
            <Code2 className="h-3.5 w-3.5" /> View query
          </button>
        </div>
      </div>

      <div className="flex-1 p-3">
        {table ? (
          <div className="overflow-auto" style={{ height }} tabIndex={0} role="region" aria-label={`${chart.title}: table`}>
            <table className="w-full text-left text-xs tabular-nums">
              <thead className="sticky top-0 bg-white text-slate-500">
                <tr>
                  {table.head.map((h, i) => (
                    <th key={i} className="border-b border-slate-200 py-1.5 pr-4 font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-slate-700">
                {table.rows.slice(0, MAX_TABLE_ROWS).map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => (
                      <td key={j} className="py-1 pr-4">
                        {formatCell(cell)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {table.rows.length > MAX_TABLE_ROWS && (
              <p className="py-2 text-xs text-slate-500">
                First {MAX_TABLE_ROWS} of {table.rows.length.toLocaleString()} rows shown.
              </p>
            )}
          </div>
        ) : ready ? (
          <ChartRenderer chartId={chart.id} spec={chart.spec_json!} height={height} />
        ) : (
          <div className="flex h-[310px] flex-col items-center justify-center rounded border border-dashed border-red-200 bg-red-50/50 p-6 text-center">
            <XCircle className="h-6 w-6 text-red-600" />
            <div className="mt-2 text-sm font-medium text-red-900">This chart could not be drawn</div>
            <p className="mt-1 max-w-md text-xs text-red-700">
              {chart.error_message || 'Open View query to see what was run.'}
            </p>
          </div>
        )}
      </div>
    </article>
  )
}

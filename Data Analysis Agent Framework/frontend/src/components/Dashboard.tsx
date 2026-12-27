import React, { useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, Code2, Download, FileText, Search, XCircle } from 'lucide-react'
import type { ChartWidget, DashboardPayload, EvidenceSelection, KPICard } from '../types/dashboard'
import { ChartCard } from './ChartCard'

const GROUP_ORDER = ['Distributions', 'Over time', 'Categories', 'Relationships', 'Data quality']

interface DashboardProps {
  payload: DashboardPayload
  onInspect: (selection: EvidenceSelection) => void
  onSelectFocus: (focus: string) => void
  onExportPdf: () => Promise<void>
  isExportingPdf: boolean
}

function StatusBadge({ status }: { status: 'ok' | 'partial' | 'error' }) {
  const styles =
    status === 'ok'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
      : status === 'partial'
        ? 'border-amber-200 bg-amber-50 text-amber-800'
        : 'border-red-200 bg-red-50 text-red-800'
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${styles}`}>
      Status: {status}
    </span>
  )
}

export const Dashboard: React.FC<DashboardProps> = ({
  payload,
  onInspect,
  onSelectFocus,
  onExportPdf,
  isExportingPdf,
}) => {
  const [showSchema, setShowSchema] = useState(false)
  const [showProvenance, setShowProvenance] = useState(false)

  const [group, setGroup] = useState('All')
  const [query, setQuery] = useState('')

  const groups = ['All', ...GROUP_ORDER.filter((g) => payload.charts.some((c) => c.group === g))]
  const needle = query.trim().toLowerCase()
  const visibleCharts = payload.charts.filter(
    (c) => (group === 'All' || c.group === group) && `${c.title} ${c.description}`.toLowerCase().includes(needle),
  )

  const openKpiEvidence = (kpi: KPICard) => {
    onInspect({
      id: kpi.id,
      kind: 'KPI',
      title: kpi.label,
      engine: kpi.engine,
      status: kpi.status,
      verification_status: kpi.verification_status,
      source_query: kpi.source_query,
      row_count: kpi.row_count,
      error_message: kpi.error_message,
      queries: payload.provenance.queries.filter((q) => q.task_id === kpi.id),
      issues: payload.provenance.verification_issues.filter((i) => i.task_id === kpi.id),
    })
  }

  const openChartEvidence = (chart: ChartWidget) => {
    onInspect({
      id: chart.id,
      kind: 'Chart',
      title: chart.title,
      engine: chart.engine,
      status: chart.status,
      verification_status: chart.verification_status,
      source_query: chart.source_query,
      row_count: chart.row_count,
      error_message: chart.error_message,
      queries: payload.provenance.queries.filter((q) => q.task_id === chart.id),
      issues: payload.provenance.verification_issues.filter((i) => i.task_id === chart.id),
    })
  }

  return (
    <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
      {/* Dataset & Action Header */}
      <div className="flex flex-col justify-between gap-4 border-b border-slate-200 pb-4 lg:flex-row lg:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-lg font-semibold tracking-tight text-slate-950">
              {payload.dataset_name}
            </h1>
            <StatusBadge status={payload.global_status} />
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
            <span className="tabular-nums">
              <strong className="font-semibold text-slate-900">
                {payload.profile.row_count.toLocaleString()}
              </strong>{' '}
              rows
            </span>
            <span className="tabular-nums">
              <strong className="font-semibold text-slate-900">
                {payload.profile.column_count}
              </strong>{' '}
              columns
            </span>
            {payload.profile.date_range && (
              <span className="tabular-nums">
                {payload.profile.date_range.min.slice(0, 10)} to{' '}
                {payload.profile.date_range.max.slice(0, 10)}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <button
            type="button"
            onClick={() => setShowSchema((v) => !v)}
            className="rounded border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 transition-colors duration-150 hover:bg-slate-50"
          >
            {showSchema ? 'Hide Schema & Correlations' : 'Schema & Correlations'}
          </button>
          <button
            type="button"
            onClick={() => void onExportPdf()}
            disabled={isExportingPdf}
            className="inline-flex items-center gap-1.5 rounded bg-slate-900 px-3.5 py-1.5 font-medium text-white transition-colors duration-150 hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-400"
          >
            <Download className="h-3.5 w-3.5" />
            {isExportingPdf ? 'Generating PDF...' : 'Export PDF Report'}
          </button>
        </div>
      </div>

      {/* Section Anchor Strip */}
      <nav aria-label="Report sections" className="flex flex-wrap items-center gap-4 text-xs text-slate-500">
        <a href="#section-kpis" className="hover:text-slate-900 hover:underline underline-offset-4">
          Key findings ({payload.kpis.length})
        </a>
        <a href="#section-synthesis" className="hover:text-slate-900 hover:underline underline-offset-4">
          Findings
        </a>
        <a href="#section-charts" className="hover:text-slate-900 hover:underline underline-offset-4">
          Charts ({payload.charts.length})
        </a>
        <a href="#section-provenance" className="hover:text-slate-900 hover:underline underline-offset-4">
          Execution Trace
        </a>
      </nav>

      {/* Quality Warning Banner (full border, no one-sided bar) */}
      {payload.profile.quality_warnings.length > 0 && (
        <div className="flex items-start gap-2.5 rounded-md border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div>
            <span className="font-semibold">Data quality checks: </span>
            <span>{payload.profile.quality_warnings.slice(0, 3).join(' ')}</span>
          </div>
        </div>
      )}

      {showSchema && (
        <section className="space-y-4 rounded-md border border-slate-200 bg-white p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-xs font-semibold text-slate-800">
              Column Profile ({payload.profile.engine_used})
            </h2>
            {payload.profile.top_correlations.length > 0 && (
              <span className="text-xs text-slate-600">
                Strongest Pearson r:{' '}
                <strong className="font-mono text-slate-900">
                  {payload.profile.top_correlations[0].col_a.split(' (')[0]} /{' '}
                  {payload.profile.top_correlations[0].col_b.split(' (')[0]} (
                  {payload.profile.top_correlations[0].pearson_r >= 0 ? '+' : ''}
                  {payload.profile.top_correlations[0].pearson_r})
                </strong>
              </span>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-slate-500">
                <tr>
                  <th className="py-1.5 pr-4 font-medium">Column</th>
                  <th className="py-1.5 pr-4 font-medium">Type</th>
                  <th className="py-1.5 pr-4 font-medium">Null %</th>
                  <th className="py-1.5 pr-4 font-medium">Median</th>
                  <th className="py-1.5 pr-4 font-medium">Std Dev</th>
                  <th className="py-1.5 pr-4 font-medium">P05 .. P95</th>
                  <th className="py-1.5 font-medium">IQR Outliers</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {payload.profile.columns.map((col) => (
                  <tr key={col.name}>
                    <td className="py-1.5 pr-4 font-medium text-slate-900">{col.name}</td>
                    <td className="py-1.5 pr-4 text-slate-600">{col.semantic_type}</td>
                    <td className="py-1.5 pr-4 font-mono tabular-nums text-slate-600">
                      {col.null_pct.toFixed(1)}%
                    </td>
                    <td className="py-1.5 pr-4 font-mono tabular-nums text-slate-600">
                      {col.median_val !== null && col.median_val !== undefined ? col.median_val : '-'}
                    </td>
                    <td className="py-1.5 pr-4 font-mono tabular-nums text-slate-600">
                      {col.std_val !== null && col.std_val !== undefined ? col.std_val : '-'}
                    </td>
                    <td className="py-1.5 pr-4 font-mono tabular-nums text-slate-600">
                      {col.p05_val !== null && col.p05_val !== undefined
                        ? `${col.p05_val} .. ${col.p95_val}`
                        : col.min_val !== null && col.min_val !== undefined
                          ? `${String(col.min_val).slice(0, 10)} .. ${String(col.max_val).slice(0, 10)}`
                          : '-'}
                    </td>
                    <td className="py-1.5 font-mono tabular-nums text-slate-600">
                      {col.outlier_count > 0 ? `${col.outlier_count} (${col.outlier_pct}%)` : '0'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Top KPI Strip */}
      <section id="section-kpis" aria-label="Key metrics">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {payload.kpis.map((kpi) => (
            <div
              key={kpi.id}
              className="flex flex-col justify-between rounded-md border border-slate-200 bg-white p-4 transition-colors duration-150 hover:border-slate-300"
            >
              <div className="flex items-start justify-between gap-2">
                <span className="text-xs font-medium text-slate-600">{kpi.label}</span>
                {kpi.verification_status === 'verified' ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" aria-label="Verified" />
                ) : kpi.verification_status === 'warning' ? (
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" aria-label="Warning" />
                ) : (
                  <XCircle className="h-4 w-4 shrink-0 text-red-600" aria-label="Failed" />
                )}
              </div>

              <div className="mt-2.5">
                {kpi.status === 'ok' ? (
                  <div className="text-2xl font-semibold tracking-tight text-slate-950 [overflow-wrap:anywhere]">
                    {kpi.formatted_value}
                  </div>
                ) : (
                  <div className="text-sm font-medium text-red-700">
                    {kpi.error_message || 'Metric calculation failed'}
                  </div>
                )}
                {kpi.delta && (
                  <div className="mt-1.5 text-xs leading-relaxed text-slate-600">
                    {kpi.delta}
                  </div>
                )}
              </div>

              <div className="mt-3.5 flex items-center justify-end border-t border-slate-100 pt-2.5 text-xs text-slate-500">
                <button
                  type="button"
                  onClick={() => openKpiEvidence(kpi)}
                  className="inline-flex items-center gap-1 font-medium text-blue-800 hover:text-blue-900 hover:underline underline-offset-4"
                >
                  <Code2 className="h-3.5 w-3.5" />
                  View query
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Structured Deep Analytical Findings Panel */}
      <section id="section-synthesis" className="rounded-md border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-slate-700" />
            <h2 className="text-sm font-semibold text-slate-900">Findings</h2>
          </div>
          <span className="text-xs text-slate-500">
            Every number comes from a checked query
          </span>
        </div>

        <p className="mt-4 max-w-[75ch] text-sm leading-relaxed text-slate-800">
          {payload.insights.executive_summary}
        </p>

        <div className="mt-6 grid grid-cols-1 gap-6 md:grid-cols-2">
          <div>
            <h3 className="text-xs font-semibold text-slate-700">What stands out</h3>
            <ul className="mt-2.5 space-y-2 text-sm text-slate-700">
              {payload.insights.key_drivers.map((driver, idx) => (
                <li key={idx} className="flex items-start gap-2.5">
                  <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-800" />
                  <span>{driver}</span>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <h3 className="text-xs font-semibold text-slate-700">Read with care</h3>
            <ul className="mt-2.5 space-y-2 text-sm text-slate-600">
              {payload.insights.caveats.map((caveat, idx) => (
                <li key={idx} className="flex items-start gap-2.5">
                  <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-600" />
                  <span>{caveat}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>

        {payload.insights.follow_up_queries.length > 0 && (
          <div className="mt-6 border-t border-slate-100 pt-4">
            <h3 className="text-xs font-semibold text-slate-700">Analytical Focus Presets</h3>
            <div className="mt-2.5 flex flex-wrap gap-2">
              {payload.insights.follow_up_queries.map((focusLabel, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onSelectFocus(focusLabel)}
                  className="rounded border border-slate-200 bg-slate-50 px-3 py-1.5 text-left text-xs font-medium text-slate-700 transition-colors duration-150 hover:border-blue-800 hover:bg-blue-50 hover:text-blue-900"
                >
                  {focusLabel}
                </button>
              ))}
            </div>
          </div>
        )}
      </section>

      <section id="section-charts" aria-label="Charts" className="scroll-mt-4 space-y-4">
        <div className="sticky top-0 z-10 -mx-1 flex flex-col gap-2 border-b border-slate-200 bg-slate-50 px-1 py-2.5 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Show charts about">
            {groups.map((g) => (
              <button
                key={g}
                type="button"
                aria-pressed={group === g}
                onClick={() => setGroup(g)}
                className="rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 aria-pressed:border-blue-800 aria-pressed:bg-blue-800 aria-pressed:text-white"
              >
                {g}{' '}
                <span className="tabular-nums opacity-70">
                  {g === 'All' ? payload.charts.length : payload.charts.filter((c) => c.group === g).length}
                </span>
              </button>
            ))}
          </div>
          <label className="relative block md:w-64">
            <span className="sr-only">Search charts by column or topic</span>
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by column or topic"
              className="w-full rounded border border-slate-300 bg-white py-1.5 pl-8 pr-2 text-xs text-slate-900"
            />
          </label>
        </div>

        {visibleCharts.length === 0 ? (
          <p className="rounded-md border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-600">
            No charts match “{query}”.{' '}
            <button
              type="button"
              className="font-medium text-blue-800 underline underline-offset-4"
              onClick={() => {
                setQuery('')
                setGroup('All')
              }}
            >
              Show all charts
            </button>
          </p>
        ) : (
          <div className="grid grid-cols-1 gap-5 lg:grid-flow-row-dense lg:grid-cols-2">
            {visibleCharts.map((chart) => (
              <ChartCard key={chart.id} chart={chart} onInspect={() => openChartEvidence(chart)} />
            ))}
          </div>
        )}
      </section>

      {/* Collapsible Execution Provenance Trace */}
      <section id="section-provenance" className="rounded-md border border-slate-200 bg-white">
        <button
          type="button"
          onClick={() => setShowProvenance((v) => !v)}
          className="flex w-full items-center justify-between px-6 py-3.5 text-left text-xs font-semibold text-slate-800 hover:bg-slate-50"
        >
          <span>
            Execution Provenance ({payload.provenance.node_traces.length} node transitions,{' '}
            {payload.provenance.queries.length} queries, {payload.provenance.retry_count} retries)
          </span>
          {showProvenance ? (
            <ChevronUp className="h-4 w-4 text-slate-500" />
          ) : (
            <ChevronDown className="h-4 w-4 text-slate-500" />
          )}
        </button>

        {showProvenance && (
          <div className="border-t border-slate-200 px-6 py-4">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-slate-500">
                  <tr>
                    <th className="py-1.5 pr-4 font-medium">Node</th>
                    <th className="py-1.5 pr-4 font-medium">Status</th>
                    <th className="py-1.5 pr-4 text-right font-medium">Latency</th>
                    <th className="py-1.5 font-medium">Detail</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {payload.provenance.node_traces.map((tr, i) => (
                    <tr key={i}>
                      <td className="py-1.5 pr-4 font-mono font-medium text-slate-900">{tr.node}</td>
                      <td className="py-1.5 pr-4 text-slate-600">{tr.status}</td>
                      <td className="py-1.5 pr-4 text-right font-mono tabular-nums text-slate-600">
                        {tr.latency_ms.toFixed(1)} ms
                      </td>
                      <td className="py-1.5 text-slate-600">{tr.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>
    </main>
  )
}

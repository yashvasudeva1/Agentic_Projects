import { useState } from 'react'
import { BarChart3 } from 'lucide-react'
import Plotly from 'plotly.js-dist-min'
import { AgentStatusStrip } from './components/AgentStatusStrip'
import { Dashboard } from './components/Dashboard'
import { EvidenceDrawer } from './components/EvidenceDrawer'
import { LandingPage } from './components/LandingPage'
import { UploadBar } from './components/UploadBar'
import type {
  DashboardPayload,
  DatasetInfo,
  EvidenceSelection,
  NodeName,
  RunStatusSnapshot,
} from './types/dashboard'

function DashboardSkeleton() {
  return (
    <div className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6" aria-busy="true" aria-label="Loading analysis">
      <div className="flex items-center justify-between border-b border-slate-200 pb-4">
        <div className="h-6 w-56 animate-pulse rounded bg-slate-200" />
        <div className="h-8 w-44 animate-pulse rounded bg-slate-200" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[0, 1, 2, 3].map((idx) => (
          <div key={idx} className="space-y-3 rounded-md border border-slate-200 bg-white p-4">
            <div className="h-3.5 w-28 animate-pulse rounded bg-slate-200" />
            <div className="h-7 w-24 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-36 animate-pulse rounded bg-slate-100" />
          </div>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {[0, 1, 2, 3].map((idx) => (
          <div key={idx} className="rounded-md border border-slate-200 bg-white p-4">
            <div className="mb-4 h-4 w-48 animate-pulse rounded bg-slate-200" />
            <div className="h-[290px] w-full animate-pulse rounded bg-slate-100" />
          </div>
        ))}
      </div>
    </div>
  )
}

export function App() {
  const [view, setView] = useState<'landing' | 'workbench'>('landing')
  const [activeDataset, setActiveDataset] = useState<DatasetInfo | null>(null)
  const [isUploading, setIsUploading] = useState(false)
  const [isRunning, setIsRunning] = useState(false)
  const [isExportingPdf, setIsExportingPdf] = useState(false)
  const [currentNode, setCurrentNode] = useState<NodeName | null>(null)
  const [completedNodes, setCompletedNodes] = useState<NodeName[]>([])
  const [retryCount, setRetryCount] = useState(0)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [dashboard, setDashboard] = useState<DashboardPayload | null>(null)
  const [evidence, setEvidence] = useState<EvidenceSelection | null>(null)

  const handleUploadFile = async (file: File) => {
    setIsUploading(true)
    setErrorMsg(null)
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await fetch('/api/datasets/upload', { method: 'POST', body: form })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'Upload failed' }))
        throw new Error(err.detail || 'Upload failed')
      }
      const uploaded: DatasetInfo = await res.json()
      setActiveDataset(uploaded)
      setView('workbench')
      await runAnalysisForDataset(uploaded)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setIsUploading(false)
    }
  }

  const runAnalysisForDataset = async (dataset: DatasetInfo, focus?: string) => {
    setIsRunning(true)
    setErrorMsg(null)
    setCurrentNode('profiler')
    setCompletedNodes([])
    setRetryCount(0)

    try {
      const startRes = await fetch('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_id: dataset.dataset_id,
          focus: focus ?? null,
        }),
      })
      if (!startRes.ok) {
        const err = await startRes.json().catch(() => ({ detail: 'Failed to start analysis' }))
        throw new Error(err.detail || 'Failed to start analysis')
      }
      const { run_id } = (await startRes.json()) as { run_id: string }

      await new Promise<void>((resolve, reject) => {
        const es = new EventSource(`/api/runs/${run_id}/events`)
        let settled = false

        es.onmessage = (evt) => {
          const snap = JSON.parse(evt.data) as RunStatusSnapshot
          setCurrentNode(snap.current_node)
          setCompletedNodes(snap.completed_nodes)
          setRetryCount(snap.retry_count)

          if (snap.status === 'completed' && snap.dashboard) {
            setDashboard(snap.dashboard)
            settled = true
            es.close()
            resolve()
          } else if (snap.status === 'failed') {
            settled = true
            es.close()
            reject(new Error(snap.error_message || 'Analysis failed'))
          }
        }

        es.onerror = async () => {
          es.close()
          if (settled) return
          try {
            const poll = await fetch(`/api/runs/${run_id}`)
            if (!poll.ok) throw new Error('Lost connection to analysis run')
            const snap = (await poll.json()) as RunStatusSnapshot
            if (snap.status === 'completed' && snap.dashboard) {
              setCompletedNodes(snap.completed_nodes)
              setDashboard(snap.dashboard)
              resolve()
            } else {
              reject(new Error(snap.error_message || 'Stream interrupted'))
            }
          } catch (e) {
            reject(e)
          }
        }
      })
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Analysis failed')
    } finally {
      setIsRunning(false)
      setCurrentNode(null)
    }
  }

  const handleExportPdf = async () => {
    if (!dashboard) return
    setIsExportingPdf(true)
    setErrorMsg(null)
    try {
      // Render from the specs, not the page: charts hidden by a tab, search or table view are included.
      const chartImages: Record<string, string> = {}
      for (const chart of dashboard.charts) {
        if (chart.status !== 'ok' || !chart.spec_json) continue
        try {
          chartImages[chart.id] = await Plotly.toImage(
            { data: chart.spec_json.data, layout: chart.spec_json.layout },
            { format: 'png', width: 960, height: 460, scale: 2 },
          )
        } catch {
          // Backend matplotlib fallback handles any uncaptured chart
        }
      }

      const res = await fetch(`/api/runs/${dashboard.run_id}/export-pdf`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ chart_images: chartImages }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'PDF export failed' }))
        throw new Error(err.detail || 'PDF export failed')
      }

      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const base = dashboard.dataset_name.replace(/\.[^.]+$/, '')
      a.download = `${base}_report_${dashboard.run_id}.pdf`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'PDF export failed')
    } finally {
      setIsExportingPdf(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <button
            type="button"
            onClick={() => setView('landing')}
            className="flex min-w-0 items-center gap-2 text-left"
          >
            <BarChart3 className="h-5 w-5 shrink-0 text-blue-800" />
            <span className="truncate text-sm font-semibold tracking-tight text-slate-950">
              Data Analysis Agents Framework
            </span>
          </button>

          <nav className="flex shrink-0 items-center gap-5 text-xs font-medium">
            <button
              type="button"
              onClick={() => setView('landing')}
              className={
                view === 'landing'
                  ? 'text-slate-950 underline decoration-2 underline-offset-4'
                  : 'text-slate-500 transition-colors hover:text-slate-900'
              }
            >
              Overview
            </button>
            <button
              type="button"
              onClick={() => setView('workbench')}
              className={
                view === 'workbench'
                  ? 'text-slate-950 underline decoration-2 underline-offset-4'
                  : 'text-slate-500 transition-colors hover:text-slate-900'
              }
            >
              Workbench
            </button>
          </nav>
        </div>
      </header>

      {view === 'landing' ? (
        <LandingPage
          onUploadFile={handleUploadFile}
          onEnterWorkbench={() => setView('workbench')}
          isUploading={isUploading}
        />
      ) : (
        <>
          <UploadBar
            activeDataset={activeDataset}
            onUploadFile={handleUploadFile}
            onRun={() => {
              if (activeDataset) void runAnalysisForDataset(activeDataset)
            }}
            isRunning={isRunning}
            isUploading={isUploading}
          />

          <AgentStatusStrip
            currentNode={currentNode}
            completedNodes={completedNodes}
            retryCount={retryCount}
            isRunning={isRunning}
            nodeTraces={dashboard?.provenance.node_traces}
          />

          {errorMsg && (
            <div className="mx-auto mt-4 max-w-7xl px-4 sm:px-6">
              <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
                {errorMsg}
              </div>
            </div>
          )}

          {isRunning && !dashboard ? (
            <DashboardSkeleton />
          ) : dashboard ? (
            <Dashboard
              key={dashboard.run_id}
              payload={dashboard}
              onInspect={(sel) => setEvidence(sel)}
              onSelectFocus={(focus) => {
                if (activeDataset) void runAnalysisForDataset(activeDataset, focus)
              }}
              onExportPdf={handleExportPdf}
              isExportingPdf={isExportingPdf}
            />
          ) : (
            <div className="mx-auto max-w-3xl px-6 py-20 text-center">
              <h2 className="text-base font-semibold text-slate-900">
                Upload a dataset to begin
              </h2>
              <p className="mt-2 text-sm text-slate-600">
                Upload a CSV or Parquet file above to run statistical profiling, DuckDB and Polars
                analytics, verification checks, interactive Plotly charts, and PDF report export.
              </p>
            </div>
          )}
        </>
      )}

      <EvidenceDrawer evidence={evidence} onClose={() => setEvidence(null)} />
    </div>
  )
}

export default App

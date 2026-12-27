import React, { useEffect, useState } from 'react'
import { AlertTriangle, Check, CheckCircle2, Code2, Copy, X, XCircle } from 'lucide-react'
import type { EvidenceSelection } from '../types/dashboard'

interface EvidenceDrawerProps {
  evidence: EvidenceSelection | null
  onClose: () => void
}

export const EvidenceDrawer: React.FC<EvidenceDrawerProps> = ({ evidence, onClose }) => {
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!evidence) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [evidence, onClose])

  if (!evidence) return null

  const copyQuery = async () => {
    if (!evidence.source_query) return
    try {
      await navigator.clipboard.writeText(evidence.source_query)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      // Clipboard API unavailable in non-secure contexts
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/30"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="drawer-enter flex h-full w-full max-w-xl flex-col border-l border-slate-200 bg-white shadow-xl"
        role="dialog"
        aria-modal="true"
        aria-label="Inspect query evidence"
      >
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <span className="font-mono text-[11px] text-slate-500">
              {evidence.kind} / {evidence.engine} / {evidence.id}
            </span>
            <h2 className="mt-0.5 text-base font-semibold text-slate-950">{evidence.title}</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1.5 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
            aria-label="Close evidence drawer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
          <div className="grid grid-cols-3 gap-3 border-b border-slate-200 pb-4 text-sm">
            <div>
              <div className="text-xs text-slate-500">Widget Status</div>
              <div className="mt-1 font-medium text-slate-900">{evidence.status}</div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Verification</div>
              <div className="mt-1 inline-flex items-center gap-1.5 font-medium">
                {evidence.verification_status === 'verified' && (
                  <>
                    <CheckCircle2 className="h-4 w-4 text-emerald-700" />
                    <span className="text-emerald-800">Verified</span>
                  </>
                )}
                {evidence.verification_status === 'warning' && (
                  <>
                    <AlertTriangle className="h-4 w-4 text-amber-600" />
                    <span className="text-amber-700">Warning</span>
                  </>
                )}
                {evidence.verification_status === 'failed' && (
                  <>
                    <XCircle className="h-4 w-4 text-red-600" />
                    <span className="text-red-700">Failed</span>
                  </>
                )}
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Returned Rows</div>
              <div className="mt-1 font-mono text-sm font-medium tabular-nums text-slate-900">
                {evidence.row_count.toLocaleString()}
              </div>
            </div>
          </div>

          {evidence.error_message && (
            <div className="rounded-md border border-red-200 bg-red-50 p-3.5 text-sm text-red-800">
              <div className="font-medium">Execution / Verification Error</div>
              <p className="mt-1 text-xs">{evidence.error_message}</p>
            </div>
          )}

          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                <Code2 className="h-3.5 w-3.5 text-blue-800" />
                Executed Query / Sandbox Code ({evidence.engine})
              </span>
              <button
                type="button"
                onClick={() => void copyQuery()}
                className="inline-flex items-center gap-1 rounded border border-slate-200 px-2.5 py-1 text-xs text-slate-600 transition-colors hover:bg-slate-50"
              >
                {copied ? <Check className="h-3 w-3 text-emerald-700" /> : <Copy className="h-3 w-3" />}
                {copied ? 'Copied' : 'Copy'}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-md border border-slate-200 bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-100">
              <code>{evidence.source_query || '(No query recorded)'}</code>
            </pre>
          </div>

          {evidence.issues.length > 0 && (
            <div>
              <h3 className="mb-2 text-xs font-semibold text-slate-700">Verification Checks</h3>
              <ul className="space-y-2">
                {evidence.issues.map((issue, idx) => (
                  <li
                    key={`${issue.check_name}-${idx}`}
                    className={`rounded-md border p-3 text-xs ${
                      issue.severity === 'error'
                        ? 'border-red-200 bg-red-50 text-red-900'
                        : 'border-amber-200 bg-amber-50 text-amber-900'
                    }`}
                  >
                    <div className="font-semibold">
                      [{issue.severity.toUpperCase()}] {issue.check_name}
                    </div>
                    <p className="mt-1">{issue.message}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {evidence.queries.length > 0 && (
            <div>
              <h3 className="mb-2 text-xs font-semibold text-slate-700">Execution Attempts</h3>
              <div className="divide-y divide-slate-200 rounded-md border border-slate-200">
                {evidence.queries.map((q, idx) => (
                  <div key={idx} className="flex items-center justify-between px-3.5 py-2.5 text-xs">
                    <div>
                      <span className="font-medium text-slate-900">Attempt #{q.attempt}</span>
                      <span className="ml-2 text-slate-500">{q.engine}</span>
                    </div>
                    <div className="flex items-center gap-3 font-mono text-slate-600">
                      <span>{q.row_count} rows</span>
                      <span>{q.latency_ms.toFixed(1)}ms</span>
                      <span
                        className={
                          q.status === 'ok' ? 'font-semibold text-emerald-700' : 'font-semibold text-red-700'
                        }
                      >
                        {q.status}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

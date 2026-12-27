import React, { useRef, useState } from 'react'
import { Play, Upload } from 'lucide-react'
import type { DatasetInfo } from '../types/dashboard'

interface UploadBarProps {
  activeDataset: DatasetInfo | null
  onUploadFile: (file: File) => Promise<void>
  onRun: () => void
  isRunning: boolean
  isUploading: boolean
}

export const UploadBar: React.FC<UploadBarProps> = ({
  activeDataset,
  onUploadFile,
  onRun,
  isRunning,
  isUploading,
}) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragActive, setDragActive] = useState(false)

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    await onUploadFile(files[0])
  }

  return (
    <section className="border-b border-slate-200 bg-white">
      <div className="mx-auto max-w-7xl px-4 py-4 sm:px-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <div
              onDragOver={(e) => {
                e.preventDefault()
                setDragActive(true)
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={(e) => {
                e.preventDefault()
                setDragActive(false)
                void handleFiles(e.dataTransfer.files)
              }}
              onClick={() => inputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click()
              }}
              className={`flex cursor-pointer items-center gap-2.5 rounded-md border border-dashed px-3.5 py-2 text-sm transition-colors ${
                dragActive
                  ? 'border-blue-800 bg-blue-50 text-blue-900'
                  : 'border-slate-300 bg-slate-50 text-slate-700 hover:border-slate-400 hover:bg-slate-100'
              }`}
            >
              <Upload className="h-4 w-4 text-slate-500" />
              <span className="font-medium">
                {isUploading ? 'Uploading...' : 'Upload CSV or Parquet'}
              </span>
              <input
                ref={inputRef}
                type="file"
                accept=".csv,.parquet,.pq"
                className="hidden"
                onChange={(e) => void handleFiles(e.target.files)}
              />
            </div>

            {activeDataset && (
              <span className="inline-flex items-center gap-1.5 rounded border border-slate-200 bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" />
                {activeDataset.dataset_name}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={onRun}
            disabled={!activeDataset || isRunning || isUploading}
            className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md bg-blue-800 px-5 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-900 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            <Play className="h-3.5 w-3.5 fill-current" />
            {isRunning ? 'Analyzing...' : 'Analyze & Visualize'}
          </button>
        </div>
      </div>
    </section>
  )
}

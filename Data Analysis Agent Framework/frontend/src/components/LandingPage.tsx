import React, { useRef, useState } from 'react'
import { Check, FileSpreadsheet, Upload } from 'lucide-react'

interface LandingPageProps {
  onUploadFile: (file: File) => Promise<void>
  onEnterWorkbench: () => void
  isUploading: boolean
}

type SpecimenTab = 'summary' | 'correlations' | 'sql'

export const LandingPage: React.FC<LandingPageProps> = ({
  onUploadFile,
  onEnterWorkbench,
  isUploading,
}) => {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [dragActive, setDragActive] = useState(false)
  const [specimenTab, setSpecimenTab] = useState<SpecimenTab>('summary')

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    await onUploadFile(files[0])
    onEnterWorkbench()
  }

  return (
    <div className="bg-white text-slate-900">
      {/* Asymmetric Editorial Split Composition */}
      <section className="mx-auto max-w-7xl px-4 pb-16 pt-10 sm:px-6 lg:pt-16">
        <div className="grid grid-cols-1 gap-10 lg:grid-cols-12 lg:items-start lg:gap-12">
          {/* Left 7 columns: Editorial Headline, Prose, Direct Dropzone */}
          <div className="lg:col-span-7">
            <h1 className="max-w-2xl font-serif text-4xl font-normal leading-[1.08] tracking-[-0.025em] text-slate-950 sm:text-5xl">
              Inspect tabular datasets before you trust a single chart.
            </h1>

            <p className="mt-5 max-w-[62ch] text-base leading-relaxed text-slate-600">
              Upload any CSV or Parquet file to compute column distributions, pairwise Pearson
              correlations, IQR outlier bounds, and seasonal or categorical slices inside read-only
              DuckDB and Polars sandboxes. Every chart traces back to its exact query and exports
              cleanly to a structured PDF report.
            </p>

            {/* Interactive Drag-and-Drop Zone */}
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
              className={`mt-7 rounded-md border p-4 transition-colors duration-150 ${
                dragActive
                  ? 'border-blue-800 bg-blue-50/70'
                  : 'border-slate-200 bg-slate-50/70'
              }`}
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-center gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded border border-slate-200 bg-white text-slate-700">
                    <FileSpreadsheet className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-sm font-medium text-slate-900">
                      {dragActive ? 'Drop dataset to analyze' : 'Drop a CSV or Parquet file here'}
                    </div>
                    <div className="text-xs text-slate-500">
                      Files up to 250 MB are profiled locally in Polars and DuckDB
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={isUploading}
                    className="inline-flex shrink-0 items-center justify-center gap-2 rounded bg-blue-800 px-4 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-blue-900 active:bg-blue-950 disabled:cursor-not-allowed disabled:bg-slate-400"
                  >
                    <Upload className="h-4 w-4" />
                    {isUploading ? 'Uploading...' : 'Upload dataset'}
                  </button>
                  <button
                    type="button"
                    onClick={onEnterWorkbench}
                    className="rounded border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 transition-colors duration-150 hover:border-slate-400 hover:bg-slate-100"
                  >
                    Workbench
                  </button>
                </div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.parquet,.pq"
                  className="hidden"
                  onChange={(e) => void handleFiles(e.target.files)}
                />
              </div>
            </div>

            <div className="mt-6 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-slate-600">
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-700" />
                Read-only SQL &amp; Polars execution
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-700" />
                Capped 2-pass verification loop
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-700" />
                Multi-page PDF brief export
              </span>
            </div>
          </div>

          {/* Right 5 columns: Interactive Verification Specimen */}
          <div className="lg:col-span-5">
            <div className="rounded-md border border-slate-300 bg-white">
              <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-3">
                <div>
                  <div className="text-xs font-semibold text-slate-900">
                    Specimen Verification Output
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                    uploaded_dataset.parquet (schema-adaptive)
                  </div>
                </div>
                <span className="rounded border border-emerald-700/25 bg-emerald-50 px-2 py-0.5 font-mono text-[11px] font-medium text-emerald-800">
                  verified
                </span>
              </div>

              {/* Interactive Specimen Switcher */}
              <div
                className="flex border-b border-slate-200 bg-white px-4 text-xs"
                role="tablist"
                aria-label="Specimen views"
              >
                {(
                  [
                    { id: 'summary', label: 'Distributions' },
                    { id: 'correlations', label: 'Correlations' },
                    { id: 'sql', label: 'Source Query' },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={specimenTab === tab.id}
                    onClick={() => setSpecimenTab(tab.id)}
                    className={`border-b-2 px-3 py-2.5 font-medium transition-colors duration-150 ${
                      specimenTab === tab.id
                        ? 'border-blue-800 text-slate-950'
                        : 'border-transparent text-slate-500 hover:text-slate-800'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="p-4">
                {specimenTab === 'summary' && (
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-200 text-slate-500">
                      <tr>
                        <th className="py-1.5 font-medium">Column</th>
                        <th className="py-1.5 text-right font-medium">Median</th>
                        <th className="py-1.5 text-right font-medium">P95</th>
                        <th className="py-1.5 text-right font-medium">Engine</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 font-mono text-[11px] tabular-nums text-slate-800">
                      <tr>
                        <td className="py-2.5 font-sans text-xs font-medium text-slate-900">
                          primary_metric
                        </td>
                        <td className="py-2.5 text-right">142.8</td>
                        <td className="py-2.5 text-right">298.4</td>
                        <td className="py-2.5 text-right text-slate-500">duckdb</td>
                      </tr>
                      <tr>
                        <td className="py-2.5 font-sans text-xs font-medium text-slate-900">
                          secondary_driver
                        </td>
                        <td className="py-2.5 text-right">38.5</td>
                        <td className="py-2.5 text-right">84.1</td>
                        <td className="py-2.5 text-right text-slate-500">duckdb</td>
                      </tr>
                      <tr>
                        <td className="py-2.5 font-sans text-xs font-medium text-slate-900">
                          iqr_outlier_rate (%)
                        </td>
                        <td className="py-2.5 text-right">1.4</td>
                        <td className="py-2.5 text-right">4.2</td>
                        <td className="py-2.5 text-right text-slate-500">polars</td>
                      </tr>
                      <tr>
                        <td className="py-2.5 font-sans text-xs font-medium text-slate-900">
                          cell_completeness (%)
                        </td>
                        <td className="py-2.5 text-right">99.6</td>
                        <td className="py-2.5 text-right">100.0</td>
                        <td className="py-2.5 text-right text-slate-500">polars</td>
                      </tr>
                    </tbody>
                  </table>
                )}

                {specimenTab === 'correlations' && (
                  <div className="space-y-2.5">
                    <div className="text-xs text-slate-500">
                      Pairwise Pearson r computed automatically in Polars
                    </div>
                    <div className="divide-y divide-slate-100 font-mono text-[11px] tabular-nums">
                      {[
                        { pair: 'metric_a / metric_b', r: '+0.942', pct: '94%' },
                        { pair: 'metric_a / volume_total', r: '+0.785', pct: '78%' },
                        { pair: 'duration / throughput', r: '+0.612', pct: '61%' },
                        { pair: 'error_rate / throughput', r: '-0.438', pct: '44%' },
                      ].map((row) => (
                        <div key={row.pair} className="flex items-center justify-between py-2">
                          <span className="truncate pr-3 text-slate-800">{row.pair}</span>
                          <div className="flex items-center gap-2.5">
                            <div className="h-1.5 w-16 overflow-hidden rounded-full bg-slate-100">
                              <div
                                className={`h-full ${row.r.startsWith('-') ? 'bg-amber-600' : 'bg-blue-800'}`}
                                style={{ width: row.pct }}
                              />
                            </div>
                            <span className="w-12 text-right font-medium text-slate-900">
                              {row.r}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {specimenTab === 'sql' && (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between text-xs text-slate-500">
                      <span>Schema-safe DuckDB window query</span>
                      <span className="font-mono text-emerald-700">verified</span>
                    </div>
                    <pre className="overflow-x-auto rounded border border-slate-200 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
                      <code>{`WITH agg AS (
  SELECT STRFTIME(DATE_TRUNC('month',
    TRY_CAST("date_col" AS TIMESTAMP)), '%Y-%m') AS period,
    AVG(TRY_CAST("metric" AS DOUBLE)) AS raw_avg,
    MAX(TRY_CAST("metric" AS DOUBLE)) AS max_value
  FROM dataset GROUP BY 1
)
SELECT period, ROUND(raw_avg, 2) AS avg_value,
  ROUND(AVG(raw_avg) OVER (
    ORDER BY period ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
  ), 2) AS rolling_3p_avg
FROM agg ORDER BY period`}</code>
                    </pre>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Architectural Hairline Ledger */}
      <section className="border-t border-slate-200 bg-slate-50/70">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="grid grid-cols-1 divide-y divide-slate-200 md:grid-cols-3 md:divide-x md:divide-y-0">
            <div className="py-8 md:pr-8">
              <h2 className="text-sm font-semibold text-slate-900">
                Read-only DuckDB and Polars sandboxes
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">
                Large Parquet and CSV datasets are profiled with Polars and queried via zero-copy
                DuckDB SQL with AST guards, disabled external access, and hard execution timeouts.
              </p>
            </div>
            <div className="py-8 md:px-8">
              <h2 className="text-sm font-semibold text-slate-900">
                Automated verification and provenance
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">
                Every computed slice is checked for empty tables, division-by-zero, unit
                consistency, and ungrouped joins. Open the Evidence Drawer on any widget to inspect
                its exact source code.
              </p>
            </div>
            <div className="py-8 md:pl-8">
              <h2 className="text-sm font-semibold text-slate-900">
                Structured PDF report export
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">
                Export verified KPI tables, quantified key drivers, statistical caveats, column
                profiles, and full-resolution Plotly visualizations directly into a multi-page PDF.
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}

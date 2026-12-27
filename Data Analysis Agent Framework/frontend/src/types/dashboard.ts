export type GlobalStatus = 'ok' | 'partial' | 'error'
export type WidgetStatus = 'ok' | 'error' | 'skipped'
export type VerificationStatus = 'verified' | 'warning' | 'failed'
export type EngineType = 'duckdb_sql' | 'pandas' | 'polars'
export type NodeName = 'profiler' | 'planner' | 'analytics' | 'verifier' | 'viz_spec' | 'narrative'

export interface ColumnProfile {
  name: string
  dtype: string
  semantic_type: 'numeric' | 'categorical' | 'datetime' | 'boolean' | 'text'
  unit?: string | null
  null_count: number
  null_pct: number
  cardinality: number
  sample_values: unknown[]
  min_val?: unknown
  max_val?: unknown
  mean_val?: number | null
  median_val?: number | null
  std_val?: number | null
  q25_val?: number | null
  q75_val?: number | null
  p05_val?: number | null
  p95_val?: number | null
  zero_pct?: number | null
  outlier_count: number
  outlier_pct: number
}

export interface CorrelationPair {
  col_a: string
  col_b: string
  pearson_r: number
}

export interface DataProfile {
  dataset_name: string
  file_format: 'csv' | 'parquet'
  engine_used: 'polars' | 'pandas'
  row_count: number
  column_count: number
  columns: ColumnProfile[]
  date_range?: { column: string; min: string; max: string } | null
  top_correlations: CorrelationPair[]
  quality_warnings: string[]
}

export interface KPICard {
  id: string
  label: string
  value: number | string | null
  formatted_value: string
  delta?: string | null
  unit?: string | null
  status: WidgetStatus
  source_query: string
  engine: EngineType
  row_count: number
  verification_status: VerificationStatus
  error_message?: string | null
}

export interface ChartWidget {
  id: string
  title: string
  chart_type: string
  group: string
  description: string
  spec_json?: {
    data: unknown[]
    layout?: Record<string, unknown>
    config?: Record<string, unknown>
  } | null
  status: WidgetStatus
  source_query: string
  engine: EngineType
  row_count: number
  verification_status: VerificationStatus
  error_message?: string | null
}

export interface InsightsPayload {
  executive_summary: string
  key_drivers: string[]
  caveats: string[]
  follow_up_queries: string[]
  synthesis_mode: 'llm' | 'deterministic'
}

export interface NodeTrace {
  node: NodeName
  status: 'completed' | 'failed' | 'retried'
  latency_ms: number
  detail: string
}

export interface QueryTrace {
  task_id: string
  engine: EngineType
  code: string
  row_count: number
  latency_ms: number
  attempt: number
  status: WidgetStatus
  error_message?: string | null
}

export interface VerificationIssue {
  task_id: string
  check_name: string
  severity: 'error' | 'warning'
  message: string
  repair_hint?: string | null
}

export interface ProvenancePayload {
  retry_count: number
  max_retries: number
  total_latency_ms: number
  node_traces: NodeTrace[]
  queries: QueryTrace[]
  verification_issues: VerificationIssue[]
}

export interface DashboardPayload {
  schema_version: string
  run_id: string
  dataset_name: string
  generated_at: string
  global_status: GlobalStatus
  profile: DataProfile
  kpis: KPICard[]
  charts: ChartWidget[]
  insights: InsightsPayload
  provenance: ProvenancePayload
}

export interface DatasetInfo {
  dataset_id: string
  dataset_name: string
  file_format: 'csv' | 'parquet'
  size_bytes: number
}

export interface RunStatusSnapshot {
  run_id: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  current_node: NodeName | null
  completed_nodes: NodeName[]
  retry_count: number
  error_message?: string | null
  dashboard?: DashboardPayload | null
}

export interface EvidenceSelection {
  id: string
  kind: 'KPI' | 'Chart'
  title: string
  engine: EngineType
  status: WidgetStatus
  verification_status: VerificationStatus
  source_query: string
  row_count: number
  error_message?: string | null
  queries: QueryTrace[]
  issues: VerificationIssue[]
}

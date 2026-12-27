import React, { useEffect, useRef } from 'react'
import Plotly from 'plotly.js-dist-min'

interface ChartRendererProps {
  chartId: string
  height?: number
  spec: {
    data: unknown[]
    layout?: Record<string, unknown>
    config?: Record<string, unknown>
  }
}

export const ChartRenderer: React.FC<ChartRendererProps> = ({ chartId, spec, height = 310 }) => {
  const containerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const layout: Record<string, unknown> = {
      ...(spec.layout ?? {}),
      autosize: true,
      height,
    }
    const config: Record<string, unknown> = {
      responsive: true,
      displaylogo: false,
      modeBarButtonsToRemove: ['lasso2d', 'select2d'],
      ...(spec.config ?? {}),
    }

    void Plotly.react(el, spec.data, layout, config)

    // Plotly only follows window resizes; cards also change width when expanded.
    const observer = new ResizeObserver(() => {
      if (el.querySelector('.plot-container')) void Plotly.Plots.resize(el)
    })
    observer.observe(el)

    return () => {
      observer.disconnect()
      Plotly.purge(el)
    }
  }, [spec, height])

  return <div ref={containerRef} data-chart-id={chartId} className="w-full" style={{ minHeight: height }} />
}

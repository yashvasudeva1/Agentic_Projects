/// <reference types="vite/client" />

declare module 'plotly.js-dist-min' {
  const Plotly: {
    react: (
      root: HTMLElement,
      data: unknown[],
      layout?: Record<string, unknown>,
      config?: Record<string, unknown>,
    ) => Promise<void>
    toImage: (
      root: HTMLElement | { data: unknown[]; layout?: Record<string, unknown> },
      opts?: { format?: 'png' | 'jpeg' | 'webp' | 'svg'; width?: number; height?: number; scale?: number },
    ) => Promise<string>
    Plots: { resize: (root: HTMLElement) => Promise<void> }
    purge: (root: HTMLElement) => void
  }
  export default Plotly
}

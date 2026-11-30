import type { ReactNode } from 'react'
import { ScrollRegion } from './scroll-region'

/**
 * List view of a graph (WCAG 1.1.1 / 2.1.1): every node and edge of a React Flow canvas or
 * Sankey as plain tables inside a native <details> disclosure, so the content is reachable
 * without a pointer, a canvas or colour.
 *
 * No hooks and no 'use client': it renders from server components (the Request Flow Sankey,
 * with `href`s) and client components (the run DAG, with `onOpen`).
 */
export interface GraphListNode {
  id: string
  label: string
  /** Column, layer or type the node belongs to. */
  group?: string
  /** Short figures: cost, tokens, status… */
  detail?: ReactNode
  href?: string
  onOpen?: () => void
}

export interface GraphListEdge {
  id: string
  source: string
  target: string
  detail?: ReactNode
  href?: string
}

export function GraphList({
  label,
  nodes,
  edges,
  groupHeader = 'Type',
  openLabel = 'Open',
  defaultOpen = false,
  className = '',
}: {
  label: string
  nodes: GraphListNode[]
  edges: GraphListEdge[]
  groupHeader?: string
  openLabel?: string
  defaultOpen?: boolean
  className?: string
}) {
  const nameById = new Map(nodes.map((n) => [n.id, n.label]))
  const hasGroup = nodes.some((n) => n.group)
  const hasNodeDetail = nodes.some((n) => n.detail != null)
  const hasEdgeDetail = edges.some((e) => e.detail != null)
  const nodeAction = nodes.some((n) => n.href || n.onOpen)
  const edgeAction = edges.some((e) => e.href)
  const cell = 'px-2 py-1.5 align-top'
  const head = 'px-2 py-1.5 text-left font-semibold text-muted-foreground'

  return (
    <details className={`group rounded-lg border border-border bg-card text-xs ${className}`} open={defaultOpen} data-graph-list="">
      <summary className="cursor-pointer select-none px-3 py-2 font-medium text-foreground">
        List view: {label} ({nodes.length} node{nodes.length === 1 ? '' : 's'}, {edges.length} connection{edges.length === 1 ? '' : 's'})
      </summary>
      <div className="space-y-3 px-3 pb-3">
        <ScrollRegion label={`${label} nodes`} className="max-h-80 overflow-y-auto">
          <table className="w-full">
            <caption className="sr-only">{label}: nodes</caption>
            <thead className="sticky top-0 bg-card">
              <tr className="border-b border-border">
                <th scope="col" className={head}>Node</th>
                {hasGroup && <th scope="col" className={head}>{groupHeader}</th>}
                {hasNodeDetail && <th scope="col" className={head}>Details</th>}
                {nodeAction && <th scope="col" className={head}><span className="sr-only">Action</span></th>}
              </tr>
            </thead>
            <tbody>
              {nodes.map((n) => (
                <tr key={n.id} className="border-b border-border/60 last:border-0">
                  <th scope="row" className={`${cell} text-left font-medium`}>{n.label}</th>
                  {hasGroup && <td className={cell}>{n.group ?? ''}</td>}
                  {hasNodeDetail && <td className={cell}>{n.detail ?? ''}</td>}
                  {nodeAction && (
                    <td className={`${cell} text-right`}>
                      {n.href ? (
                        <a href={n.href} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
                          {openLabel}<span className="sr-only"> {n.label}</span>
                        </a>
                      ) : n.onOpen ? (
                        <button type="button" onClick={n.onOpen} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
                          {openLabel}<span className="sr-only"> {n.label}</span>
                        </button>
                      ) : null}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
        {edges.length > 0 && (
          <ScrollRegion label={`${label} connections`} className="max-h-80 overflow-y-auto">
            <table className="w-full">
              <caption className="sr-only">{label}: connections</caption>
              <thead className="sticky top-0 bg-card">
                <tr className="border-b border-border">
                  <th scope="col" className={head}>From</th>
                  <th scope="col" className={head}>To</th>
                  {hasEdgeDetail && <th scope="col" className={head}>Details</th>}
                  {edgeAction && <th scope="col" className={head}><span className="sr-only">Action</span></th>}
                </tr>
              </thead>
              <tbody>
                {edges.map((e) => {
                  const from = nameById.get(e.source) ?? e.source
                  const to = nameById.get(e.target) ?? e.target
                  return (
                    <tr key={e.id} className="border-b border-border/60 last:border-0">
                      <td className={cell}>{from}</td>
                      <td className={cell}>{to}</td>
                      {hasEdgeDetail && <td className={cell}>{e.detail ?? ''}</td>}
                      {edgeAction && (
                        <td className={`${cell} text-right`}>
                          {e.href && (
                            <a href={e.href} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
                              {openLabel}<span className="sr-only"> {from} to {to}</span>
                            </a>
                          )}
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </div>
    </details>
  )
}

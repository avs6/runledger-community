'use client'

import { useEffect, useId, useRef } from 'react'
import { Panel, useReactFlow } from '@xyflow/react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Maximize, Minus, Plus } from 'lucide-react'

/**
 * Keyboard and visible controls for a React Flow canvas (WCAG 2.1.1). Render it as a child
 * of <ReactFlow> and give the canvas `tabIndex={0}` plus the `aria-label`/`aria-describedby`
 * from `flowCanvasProps`.
 *
 * With focus on the canvas or a node:
 * - Arrow keys pan (Shift = bigger steps); + / = zoom in, - zoom out, 0 fits the view.
 * - Tab moves between nodes; Enter on a node calls `onActivateNode` (same as a click).
 *
 * Read-only graphs should pass `nodesDraggable={false}` to <ReactFlow> so arrow keys on a
 * selected node pan instead of moving it.
 */
export const FLOW_KEYBOARD_HELP =
  'Arrow keys pan, plus and minus zoom, 0 fits the graph. Tab moves between nodes; Enter opens the focused node.'

export function flowCanvasProps(label: string, helpId: string) {
  return { tabIndex: 0, 'aria-label': label, 'aria-describedby': helpId }
}

function isTyping(el: Element | null): boolean {
  return !!el?.closest('input, textarea, select, [contenteditable="true"]')
}

export function FlowKeyboardControls({
  helpId,
  onActivateNode,
  panStep = 80,
}: {
  helpId: string
  onActivateNode?: (id: string) => void
  panStep?: number
}) {
  const rf = useReactFlow()
  const ref = useRef<HTMLDivElement>(null)
  const activate = useRef(onActivateNode)
  activate.current = onActivateNode

  const pan = (dx: number, dy: number) => {
    const v = rf.getViewport()
    void rf.setViewport({ x: v.x + dx, y: v.y + dy, zoom: v.zoom }, { duration: 120 })
  }

  useEffect(() => {
    const root = ref.current?.closest('.react-flow') as HTMLElement | null
    if (!root) return
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as Element | null
      if (isTyping(target) || e.altKey || e.ctrlKey || e.metaKey) return
      // The panel's own buttons handle Enter/Space natively.
      if (target?.closest('[data-flow-controls]')) return
      const nodeEl = target?.closest<HTMLElement>('.react-flow__node')
      if (nodeEl && e.key === 'Enter') {
        const id = nodeEl.dataset.id
        if (id && activate.current) {
          e.preventDefault()
          activate.current(id)
        }
        return
      }
      // A selected, draggable node moves with the arrows (React Flow's own behaviour).
      if (nodeEl?.classList.contains('draggable') && nodeEl.classList.contains('selected')) return
      const step = e.shiftKey ? panStep * 3 : panStep
      const v = rf.getViewport()
      let handled = true
      switch (e.key) {
        case 'ArrowLeft': void rf.setViewport({ ...v, x: v.x + step }, { duration: 120 }); break
        case 'ArrowRight': void rf.setViewport({ ...v, x: v.x - step }, { duration: 120 }); break
        case 'ArrowUp': void rf.setViewport({ ...v, y: v.y + step }, { duration: 120 }); break
        case 'ArrowDown': void rf.setViewport({ ...v, y: v.y - step }, { duration: 120 }); break
        case '+': case '=': void rf.zoomIn({ duration: 120 }); break
        case '-': case '_': void rf.zoomOut({ duration: 120 }); break
        case '0': void rf.fitView({ duration: 200, padding: 0.2 }); break
        default: handled = false
      }
      if (handled) {
        e.preventDefault()
        e.stopPropagation()
      }
    }
    root.addEventListener('keydown', onKey)
    return () => root.removeEventListener('keydown', onKey)
  }, [rf, panStep])

  const btn =
    'flex h-7 w-7 items-center justify-center rounded border border-slate-200 bg-white text-slate-700 shadow-sm hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700'
  return (
    <Panel position="bottom-left">
      <div ref={ref} data-flow-controls="" role="group" aria-label="Graph view controls" className="grid grid-cols-3 gap-1">
        <span className="sr-only" id={helpId}>{FLOW_KEYBOARD_HELP}</span>
        <button type="button" className={btn} onClick={() => void rf.zoomIn({ duration: 120 })} aria-label="Zoom in" title="Zoom in (+)"><Plus className="h-3.5 w-3.5" aria-hidden /></button>
        <button type="button" className={btn} onClick={() => pan(0, panStep)} aria-label="Pan up" title="Pan up (↑)"><ArrowUp className="h-3.5 w-3.5" aria-hidden /></button>
        <button type="button" className={btn} onClick={() => void rf.zoomOut({ duration: 120 })} aria-label="Zoom out" title="Zoom out (-)"><Minus className="h-3.5 w-3.5" aria-hidden /></button>
        <button type="button" className={btn} onClick={() => pan(panStep, 0)} aria-label="Pan left" title="Pan left (←)"><ArrowLeft className="h-3.5 w-3.5" aria-hidden /></button>
        <button type="button" className={btn} onClick={() => void rf.fitView({ duration: 200, padding: 0.2 })} aria-label="Fit graph to view" title="Fit (0)"><Maximize className="h-3.5 w-3.5" aria-hidden /></button>
        <button type="button" className={btn} onClick={() => pan(-panStep, 0)} aria-label="Pan right" title="Pan right (→)"><ArrowRight className="h-3.5 w-3.5" aria-hidden /></button>
        <span aria-hidden />
        <button type="button" className={btn} onClick={() => pan(0, -panStep)} aria-label="Pan down" title="Pan down (↓)"><ArrowDown className="h-3.5 w-3.5" aria-hidden /></button>
        <span aria-hidden />
      </div>
    </Panel>
  )
}

/** Stable id for the canvas help text. */
export function useFlowHelpId(): string {
  return `${useId()}-flow-help`
}

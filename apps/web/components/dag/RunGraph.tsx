'use client'

import { useCallback, useMemo, useState } from 'react'
import {
  ReactFlow,
  Background,
  MiniMap,
  useNodesState,
  useEdgesState,
  type Node,
  type Edge,
} from '@xyflow/react'
import dagre from 'dagre'
import '@xyflow/react/dist/style.css'
import type { GraphNode, GraphEdge } from '@/types/api'
import { SpanNode } from './SpanNode'
import SpanDetailPanel from './SpanDetailPanel'
import { PALETTE } from '@/lib/tokens'
import { FlowKeyboardControls, flowCanvasProps, useFlowHelpId } from '@/components/ui/flow-keyboard'
import { GraphList } from '@/components/ui/graph-list'
import { formatCost, formatTokens } from '@/lib/utils'

function nodeSummary(n: GraphNode): string {
  const d = n.data
  const parts = [d.span_type ?? 'span']
  if (d.status === 'error' || d.status === 'failed') parts.push('error')
  if (d.cost_usd != null) parts.push(formatCost(d.cost_usd))
  if (d.input_tokens != null && d.output_tokens != null) parts.push(`${formatTokens((d.input_tokens ?? 0) + (d.output_tokens ?? 0))} tokens`)
  return parts.join(', ')
}

const nodeTypes = { span: SpanNode }

const NODE_WIDTH = 200
const NODE_HEIGHT = 80

function applyDagreLayout(
  nodes: Node[],
  edges: Edge[],
): { nodes: Node[]; edges: Edge[] } {
  const g = new dagre.graphlib.Graph()
  g.setDefaultEdgeLabel(() => ({}))
  g.setGraph({ rankdir: 'TB', nodesep: 40, ranksep: 60 })

  nodes.forEach((n) => g.setNode(n.id, { width: NODE_WIDTH, height: NODE_HEIGHT }))
  edges.forEach((e) => g.setEdge(e.source, e.target))
  dagre.layout(g)

  return {
    nodes: nodes.map((n) => {
      const pos = g.node(n.id)
      return {
        ...n,
        position: { x: pos.x - NODE_WIDTH / 2, y: pos.y - NODE_HEIGHT / 2 },
      }
    }),
    edges,
  }
}

export default function RunGraph({
  graphNodes,
  graphEdges,
}: {
  graphNodes: GraphNode[]
  graphEdges: GraphEdge[]
}) {
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null)
  const helpId = useFlowHelpId()

  const { nodes: layoutNodes, edges: layoutEdges } = useMemo(() => {
    const rawNodes: Node[] = graphNodes.map((n) => ({
      id: n.id,
      type: 'span',
      data: { ...n.data, label: n.label },
      position: { x: 0, y: 0 },
      ariaLabel: `${n.label}: ${nodeSummary(n)}`,
    }))
    const rawEdges: Edge[] = graphEdges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      type: 'smoothstep',
      style: { stroke: `var(--graph-edge, ${PALETTE.gray300})` },
    }))
    return applyDagreLayout(rawNodes, rawEdges)
  }, [graphNodes, graphEdges])

  const [nodes, , onNodesChange] = useNodesState(layoutNodes)
  const [edges, , onEdgesChange] = useEdgesState(layoutEdges)

  const nodeById = useMemo(
    () => Object.fromEntries(graphNodes.map((n) => [n.id, n])),
    [graphNodes],
  )

  const onNodeClick = useCallback(
    (_: React.MouseEvent, node: Node) => {
      setSelectedNode(nodeById[node.id] ?? null)
    },
    [nodeById],
  )

  const openNode = useCallback((id: string) => setSelectedNode(nodeById[id] ?? null), [nodeById])

  return (
    <div className="space-y-2">
    <div className="relative h-[480px] w-full overflow-hidden rounded-xl border border-gray-200 dark:border-gray-700 [--graph-bg-dot:theme(colors.gray.200)] dark:[--graph-bg-dot:theme(colors.slate.700)] [--graph-minimap-node:theme(colors.gray.200)] dark:[--graph-minimap-node:theme(colors.slate.600)] [--graph-minimap-mask:rgba(255,255,255,0.6)] dark:[--graph-minimap-mask:rgba(0,0,0,0.5)] [--graph-edge:theme(colors.gray.300)] dark:[--graph-edge:theme(colors.slate.600)]">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={onNodeClick}
        nodeTypes={nodeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        {...flowCanvasProps('Run graph: spans and their parent-child links', helpId)}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.2}
        maxZoom={2}
        className="bg-gray-50 dark:bg-slate-900"
      >
        <Background color={`var(--graph-bg-dot, ${PALETTE.gray200})`} gap={20} />
        <FlowKeyboardControls helpId={helpId} onActivateNode={openNode} />
        <MiniMap nodeColor={`var(--graph-minimap-node, ${PALETTE.gray200})`} maskColor="var(--graph-minimap-mask, rgba(255,255,255,0.6))" className="!hidden dark:bg-slate-800 sm:!block" />
      </ReactFlow>
      <SpanDetailPanel
        node={selectedNode}
        onClose={() => setSelectedNode(null)}
      />
    </div>
    <GraphList
      label="Run graph"
      openLabel="Details"
      nodes={graphNodes.map((n) => ({ id: n.id, label: n.label, group: n.data.span_type ?? 'span', detail: nodeSummary(n), onOpen: () => openNode(n.id) }))}
      edges={graphEdges.map((e) => ({ id: e.id, source: e.source, target: e.target }))}
      groupHeader="Span type"
    />
    </div>
  )
}

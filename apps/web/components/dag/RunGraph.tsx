'use client'

import { useCallback, useMemo, useState } from 'react'
import {
  ReactFlow,
  Background,
  Controls,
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

  const { nodes: layoutNodes, edges: layoutEdges } = useMemo(() => {
    const rawNodes: Node[] = graphNodes.map((n) => ({
      id: n.id,
      type: 'span',
      data: { ...n.data, label: n.label },
      position: { x: 0, y: 0 },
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

  return (
    <div className="relative h-full w-full [--graph-bg-dot:theme(colors.gray.200)] dark:[--graph-bg-dot:theme(colors.slate.700)] [--graph-minimap-node:theme(colors.gray.200)] dark:[--graph-minimap-node:theme(colors.slate.600)] [--graph-minimap-mask:rgba(255,255,255,0.6)] dark:[--graph-minimap-mask:rgba(0,0,0,0.5)] [--graph-edge:theme(colors.gray.300)] dark:[--graph-edge:theme(colors.slate.600)]">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={onNodeClick}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.2}
        maxZoom={2}
        className="bg-gray-50 dark:bg-slate-900"
      >
        <Background color={`var(--graph-bg-dot, ${PALETTE.gray200})`} gap={20} />
        <Controls className="dark:[&>button]:bg-slate-800 dark:[&>button]:border-slate-600 dark:[&>button]:text-slate-300 dark:[&>button:hover]:bg-slate-700" />
        <MiniMap nodeColor={`var(--graph-minimap-node, ${PALETTE.gray200})`} maskColor="var(--graph-minimap-mask, rgba(255,255,255,0.6))" className="dark:bg-slate-800" />
      </ReactFlow>
      <SpanDetailPanel
        node={selectedNode}
        onClose={() => setSelectedNode(null)}
      />
    </div>
  )
}

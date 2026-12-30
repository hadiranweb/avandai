import { useState, useEffect, useCallback } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  type Node,
  type Edge,
  type NodeTypes,
  Handle,
  Position,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { api, type Node as ApiNode } from './api';
import { ChatPanel } from './ChatPanel';
import { NodePanel } from './NodePanel';

// Type colors (clay aesthetic)
const TYPE_COLORS: Record<string, string> = {
  project: '#8B2500',
  category: '#555555',
  character: '#C4956A',
  facet: '#D4A853',
  costume: '#A0522D',
  voice: '#8FBC5F',
  environment: '#7B8B6F',
  zone: '#556B2F',
  lighting: '#D4A853',
  camera_rule: '#6B7B8D',
  material: '#8B7355',
  vfx: '#9B59B6',
  sound_rule: '#2980B9',
  prop: '#A0522D',
  palette: '#E67E22',
  scene: '#556B2F',
  shot: '#6B7B8D',
  beat: '#7F8C8D',
  prompt: '#1ABC9C',
  input_doc: '#95A5A6',
};

const TYPE_ICONS: Record<string, string> = {
  project: '🎬', category: '📁', character: '👤', facet: '🎭',
  costume: '👗', voice: '🎤', environment: '🌍', zone: '📍',
  lighting: '💡', camera_rule: '📷', material: '🧱', vfx: '✨',
  sound_rule: '🔊', prop: '🔧', palette: '🎨', scene: '🎞',
  shot: '📷', beat: '💥', prompt: '⚡', input_doc: '📄',
};

// Custom node component
function GraphNode({ data }: { data: { label: string; type: string; status: string; id: string } }) {
  const color = TYPE_COLORS[data.type] || '#555';
  const icon = TYPE_ICONS[data.type] || '📦';
  const statusColor = data.status === 'approved' ? '#4CAF50' : data.status === 'in_review' ? '#D4A853' : '#8FBC5F';

  return (
    <div className="px-3 py-2 rounded-lg min-w-[120px]" style={{
      background: '#242424',
      border: `2px solid ${color}`,
      boxShadow: `0 2px 8px ${color}33`,
    }}>
      <Handle type="target" position={Position.Top} style={{ background: color }} />
      <div className="flex items-center gap-2">
        <span className="text-base">{icon}</span>
        <div>
          <div className="text-xs font-medium text-white truncate max-w-[140px]">{data.label}</div>
          <div className="flex items-center gap-1 mt-0.5">
            <div className="w-1.5 h-1.5 rounded-full" style={{ background: statusColor }} />
            <span className="text-[10px]" style={{ color: '#8a8580' }}>{data.type}</span>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} style={{ background: color }} />
    </div>
  );
}

const nodeTypes: NodeTypes = { custom: GraphNode };

function App() {
  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedNodeData, setSelectedNodeData] = useState<ApiNode | null>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [manifest, setManifest] = useState<{ total_nodes: number; total_edges: number } | null>(null);

  // Load graph data
  useEffect(() => {
    loadGraph();
  }, []);

  const loadGraph = async () => {
    setLoading(true);
    try {
      const manifestData = await api.getManifest();
      setManifest(manifestData);

      // KNOWN GAP (T6): fixed id list of the sample project until a node-list endpoint exists.
      const allNodes: ApiNode[] = [];
      const nodeIds = [
        'PRJ_01', 'CAT_CHARACTERS', 'CAT_ENVIRONMENTS', 'CAT_INPUTS', 'CAT_SHOTS',
        'CHR_01', 'CHR_01.face', 'CHR_01.costume_01', 'CHR_01.voice',
        'DOC_01', 'ENV_01', 'ENV_01.zone_entrance',
        'LGT_01', 'MAT_01', 'PAL_01', 'PMT_01',
        'PRP_01', 'SC01', 'SC01_SH01', 'SC01_SH01_B01',
        'SND_01', 'VFX_01', 'CAM_01',
      ];

      const loadedNodes = await Promise.all(
        nodeIds.map(id => api.getNode(id).catch(() => null))
      );
      const validNodes = loadedNodes.filter((n): n is ApiNode => n !== null);
      allNodes.push(...validNodes);

      // Convert to React Flow nodes
      const rfNodes: Node[] = allNodes.map((n, i) => ({
        id: n.id,
        type: 'custom',
        position: layoutNode(n, i, allNodes.length),
        data: { label: n.title, type: n.type, status: n.status, id: n.id },
      }));

      // Convert links to edges
      const rfEdges: Edge[] = [];
      for (const n of allNodes) {
        // Containment edges
        for (const childId of n.children) {
          rfEdges.push({
            id: `${n.id}->${childId}`,
            source: n.id,
            target: childId,
            type: 'smoothstep',
            style: { stroke: '#555', strokeWidth: 1.5 },
            label: 'contains',
          });
        }
        // Reference edges
        for (const link of n.links) {
          rfEdges.push({
            id: `${n.id}-link-${link.to}`,
            source: n.id,
            target: link.to,
            type: 'smoothstep',
            style: { stroke: TYPE_COLORS[link.rel] || '#8FBC5F', strokeWidth: 1, strokeDasharray: '5,5' },
            label: link.rel,
          });
        }
      }

      setNodes(rfNodes);
      setEdges(rfEdges);
    } catch (err) {
      console.error('Failed to load graph:', err);
    }
    setLoading(false);
  };

  // Handle node click
  const onNodeClick = useCallback(async (_: unknown, node: Node) => {
    setSelectedNodeId(node.id);
    try {
      const data = await api.getNode(node.id);
      setSelectedNodeData(data);
    } catch {
      setSelectedNodeData(null);
    }
  }, []);

  // Open chat for selected node
  const openChat = () => {
    if (selectedNodeId) {
      setChatOpen(true);
    }
  };

  // Handle chat response
  const handleChatResponse = (response: { session_id: string }) => {
    setSessionId(response.session_id);
  };

  return (
    <div className="h-screen flex flex-col" style={{ background: 'var(--bg)' }}>
      {/* Header */}
      <header className="flex items-center justify-between px-4 py-2 border-b" style={{ borderColor: 'var(--border)', background: 'var(--panel)' }}>
        <div className="flex items-center gap-3">
          <span className="text-xl">🎬</span>
          <h1 className="text-lg font-semibold" style={{ color: 'var(--wheat)' }}>
            هادی <span className="text-xs font-normal" style={{ color: 'var(--text-dim)' }}>haddi</span>
          </h1>
          {manifest && (
            <span className="text-xs px-2 py-0.5 rounded" style={{ background: 'var(--border)', color: 'var(--text-dim)' }}>
              {manifest.total_nodes} nodes · {manifest.total_edges} edges
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {selectedNodeId && (
            <button className="clay-button" onClick={openChat}>
              💬 Chat
            </button>
          )}
          <button className="clay-button secondary" onClick={loadGraph}>
            🔄 Reload
          </button>
        </div>
      </header>

      {/* Main content */}
      <div className="flex flex-1 overflow-hidden">
        {/* Graph */}
        <div className="flex-1">
          {loading ? (
            <div className="flex items-center justify-center h-full">
              <div className="text-lg" style={{ color: 'var(--text-dim)' }}>Loading graph...</div>
            </div>
          ) : (
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodeClick={onNodeClick}
              fitView
              minZoom={0.2}
              maxZoom={2}
            >
              <Background color="#333" gap={20} />
              <Controls style={{ background: 'var(--panel)', border: '1px solid var(--border)' }} />
              <MiniMap
                nodeColor={(n) => TYPE_COLORS[n.data?.type as string] || '#555'}
                style={{ background: 'var(--panel)', border: '1px solid var(--border)' }}
              />
            </ReactFlow>
          )}
        </div>

        {/* Side panel */}
        {chatOpen && selectedNodeId ? (
          <ChatPanel
            nodeId={selectedNodeId}
            sessionId={sessionId}
            onClose={() => setChatOpen(false)}
            onResponse={handleChatResponse}
          />
        ) : selectedNodeData ? (
          <NodePanel node={selectedNodeData} onChat={openChat} />
        ) : (
          <div className="w-80 p-4 border-l flex flex-col items-center justify-center" style={{ borderColor: 'var(--border)', background: 'var(--panel)' }}>
            <div className="text-4xl mb-3">👆</div>
            <div className="text-sm text-center" style={{ color: 'var(--text-dim)' }}>
              Click a node to see details
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// Layout helper — simple grid layout
function layoutNode(_node: ApiNode, index: number, total: number) {
  const cols = Math.ceil(Math.sqrt(total));
  const row = Math.floor(index / cols);
  const col = index % cols;
  return { x: col * 200 + 50, y: row * 120 + 50 };
}

export default App;

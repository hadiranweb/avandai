// API client for the haddi API (generated OpenAPI client replaces this in T5/T6)

const BASE = '/api';

export interface Node {
  id: string;
  type: string;
  title: string;
  summary: string;
  rev: number;
  status: string;
  locked: boolean;
  stale: boolean;
  data: Record<string, unknown>;
  provenance: Record<string, string>;
  parent: string | null;
  children: string[];
  links: { rel: string; to: string }[];
  meta: Record<string, unknown>;
}

export interface Manifest {
  total_nodes: number;
  total_edges: number;
  generated_at: string;
}

export interface TypeInfo {
  name: string;
  schema_version: string;
  agents: string[];
  write_scope: string[];
  allowed_parent: string[];
  allowed_children: string[];
  allowed_links: Record<string, string[]>;
}

export interface ChatResponse {
  response: string;
  session_id: string;
  agent_type: string;
  focused_node: string;
  iterations: number;
  tool_calls: { tool: string; arguments: Record<string, unknown>; result: unknown }[];
  pending_patches: unknown[];
}

export interface Session {
  session_id: string;
  focused_node_id: string;
  agent_type: string;
  message_count: number;
  pending_count: number;
  last_active: string;
}

// API functions
export const api = {
  // Nodes
  async getNode(id: string): Promise<Node> {
    const res = await fetch(`${BASE}/nodes/${id}`);
    if (!res.ok) throw new Error(`Node ${id} not found`);
    return res.json();
  },

  async getChildren(id: string): Promise<{ nodes: Partial<Node>[] }> {
    const res = await fetch(`${BASE}/nodes/${id}/children`);
    return res.json();
  },

  async getContext(id: string) {
    const res = await fetch(`${BASE}/nodes/${id}/context`);
    return res.json();
  },

  // Manifest
  async getManifest(): Promise<Manifest> {
    const res = await fetch(`${BASE}/manifest`);
    return res.json();
  },

  async validate(): Promise<{ valid: boolean; errors: string[]; warnings: string[]; node_count: number }> {
    const res = await fetch(`${BASE}/validate`, { method: 'POST' });
    return res.json();
  },

  async getTypes(): Promise<{ types: TypeInfo[] }> {
    const res = await fetch(`${BASE}/types`);
    return res.json();
  },

  // Chat
  async chat(nodeId: string, message: string, sessionId?: string, agentType?: string): Promise<ChatResponse> {
    const res = await fetch(`${BASE}/chat/${nodeId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message,
        session_id: sessionId,
        agent_type: agentType,
      }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Chat failed');
    }
    return res.json();
  },

  // Sessions
  async getSessions(): Promise<{ sessions: Session[] }> {
    const res = await fetch(`${BASE}/sessions`);
    return res.json();
  },

  async commitSession(sessionId: string) {
    const res = await fetch(`${BASE}/sessions/${sessionId}/commit`, { method: 'POST' });
    return res.json();
  },

  async discardSession(sessionId: string) {
    const res = await fetch(`${BASE}/sessions/${sessionId}/discard`, { method: 'POST' });
    return res.json();
  },

  // Events
  async getEvents() {
    const res = await fetch(`${BASE}/events`);
    return res.json();
  },

  // Health
  async health() {
    const res = await fetch('/health');
    return res.json();
  },
};

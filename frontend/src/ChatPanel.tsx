import { useState } from 'react';
import { api } from './api';

interface Message {
  role: 'user' | 'assistant';
  content: string;
  toolCalls?: { tool: string; result: unknown }[];
}

interface Props {
  nodeId: string;
  sessionId: string | null;
  onClose: () => void;
  onResponse: (response: { session_id: string }) => void;
}

export function ChatPanel({ nodeId, sessionId, onClose, onResponse }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [currentSessionId, setCurrentSessionId] = useState(sessionId);
  const [pendingPatches, setPendingPatches] = useState<unknown[]>([]);

  const sendMessage = async () => {
    if (!input.trim() || loading) return;

    const userMsg = input.trim();
    setInput('');
    setMessages(prev => [...prev, { role: 'user', content: userMsg }]);
    setLoading(true);

    try {
      const response = await api.chat(nodeId, userMsg, currentSessionId || undefined);
      
      const assistantMsg: Message = {
        role: 'assistant',
        content: response.response,
        toolCalls: response.tool_calls.map(tc => ({
          tool: tc.tool,
          result: tc.result,
        })),
      };
      
      setMessages(prev => [...prev, assistantMsg]);
      setCurrentSessionId(response.session_id);
      setPendingPatches(response.pending_patches);
      onResponse({ session_id: response.session_id });
    } catch (err) {
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `Error: ${err instanceof Error ? err.message : 'Unknown error'}`,
      }]);
    }
    
    setLoading(false);
  };

  const commitChanges = async () => {
    if (!currentSessionId) return;
    try {
      const result = await api.commitSession(currentSessionId);
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `✅ Changes committed! ${JSON.stringify(result.results)}`,
      }]);
      setPendingPatches([]);
    } catch (err) {
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `Commit failed: ${err instanceof Error ? err.message : 'Unknown error'}`,
      }]);
    }
  };

  const discardChanges = async () => {
    if (!currentSessionId) return;
    try {
      await api.discardSession(currentSessionId);
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: '🗑️ Changes discarded.',
      }]);
      setPendingPatches([]);
    } catch (err) {
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `Discard failed: ${err instanceof Error ? err.message : 'Unknown error'}`,
      }]);
    }
  };

  return (
    <div className="w-96 border-l flex flex-col" style={{ borderColor: 'var(--border)', background: 'var(--panel)' }}>
      {/* Header */}
      <div className="p-3 border-b flex items-center justify-between" style={{ borderColor: 'var(--border)' }}>
        <div>
          <h3 className="text-sm font-semibold" style={{ color: 'var(--wheat)' }}>💬 Scoped Chat</h3>
          <span className="text-[10px]" style={{ color: 'var(--text-dim)' }}>
            Focused: {nodeId} {currentSessionId && `· Session: ${currentSessionId.slice(0, 12)}...`}
          </span>
        </div>
        <button className="text-lg" onClick={onClose} style={{ color: 'var(--text-dim)' }}>×</button>
      </div>

      {/* Messages */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {messages.length === 0 && (
          <div className="text-center py-8" style={{ color: 'var(--text-dim)' }}>
            <div className="text-3xl mb-2">💬</div>
            <div className="text-sm">Ask questions about this node.<br/>The agent has scoped context.</div>
          </div>
        )}
        
        {messages.map((msg, i) => (
          <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            <div className={msg.role === 'user' ? 'chat-bubble-user' : 'chat-bubble-assistant'}>
              <div className="text-sm whitespace-pre-wrap">{msg.content}</div>
              {msg.toolCalls && msg.toolCalls.length > 0 && (
                <div className="mt-2 pt-2 border-t" style={{ borderColor: 'var(--border)' }}>
                  {msg.toolCalls.map((tc, j) => (
                    <div key={j} className="text-[10px] mt-1 px-2 py-1 rounded" style={{ background: 'var(--bg)' }}>
                      🔧 <strong>{tc.tool}</strong>
                      <pre className="mt-1 text-[9px] overflow-x-auto" style={{ color: 'var(--text-dim)' }}>
                        {JSON.stringify(tc.result, null, 1).slice(0, 200)}
                      </pre>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}
        
        {loading && (
          <div className="flex justify-start">
            <div className="chat-bubble-assistant">
              <div className="flex gap-1">
                <div className="w-2 h-2 rounded-full animate-bounce" style={{ background: 'var(--text-dim)', animationDelay: '0ms' }} />
                <div className="w-2 h-2 rounded-full animate-bounce" style={{ background: 'var(--text-dim)', animationDelay: '150ms' }} />
                <div className="w-2 h-2 rounded-full animate-bounce" style={{ background: 'var(--text-dim)', animationDelay: '300ms' }} />
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Pending patches */}
      {pendingPatches.length > 0 && (
        <div className="p-3 border-t flex gap-2" style={{ borderColor: 'var(--border)', background: 'var(--bg)' }}>
          <button className="clay-button text-xs flex-1" onClick={commitChanges}>
            ✅ Commit ({pendingPatches.length})
          </button>
          <button className="clay-button danger text-xs flex-1" onClick={discardChanges}>
            🗑️ Discard
          </button>
        </div>
      )}

      {/* Input */}
      <div className="p-3 border-t" style={{ borderColor: 'var(--border)' }}>
        <div className="flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && sendMessage()}
            placeholder="Ask about this node..."
            className="flex-1 px-3 py-2 rounded-lg text-sm outline-none"
            style={{ background: 'var(--bg)', border: '1px solid var(--border)', color: 'var(--text)' }}
            disabled={loading}
          />
          <button className="clay-button" onClick={sendMessage} disabled={loading}>
            ➤
          </button>
        </div>
      </div>
    </div>
  );
}

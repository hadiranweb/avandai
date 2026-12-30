import { type Node as ApiNode } from './api';

const TYPE_ICONS: Record<string, string> = {
  project: '🎬', category: '📁', character: '👤', facet: '🎭',
  costume: '👗', voice: '🎤', environment: '🌍', zone: '📍',
  lighting: '💡', camera_rule: '📷', material: '🧱', vfx: '✨',
  sound_rule: '🔊', prop: '🔧', palette: '🎨', scene: '🎞',
  shot: '📷', beat: '💥', prompt: '⚡', input_doc: '📄',
};

interface Props {
  node: ApiNode;
  onChat: () => void;
}

export function NodePanel({ node, onChat }: Props) {
  const icon = TYPE_ICONS[node.type] || '📦';

  return (
    <div className="w-96 border-l overflow-y-auto" style={{ borderColor: 'var(--border)', background: 'var(--panel)' }}>
      {/* Header */}
      <div className="p-4 border-b" style={{ borderColor: 'var(--border)' }}>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="text-2xl">{icon}</span>
            <div>
              <h2 className="text-base font-semibold" style={{ color: 'var(--wheat)' }}>{node.title}</h2>
              <span className="text-xs" style={{ color: 'var(--text-dim)' }}>{node.type} · rev {node.rev}</span>
            </div>
          </div>
          <span className={`badge badge-${node.status}`}>
            {node.status}
          </span>
        </div>
        <p className="text-sm mt-2" style={{ color: 'var(--text-dim)' }}>{node.summary}</p>
      </div>

      {/* Actions */}
      <div className="p-3 border-b flex gap-2" style={{ borderColor: 'var(--border)' }}>
        <button className="clay-button flex-1 text-sm" onClick={onChat}>
          💬 Scoped Chat
        </button>
      </div>

      {/* Data */}
      <div className="p-4 border-b" style={{ borderColor: 'var(--border)' }}>
        <h3 className="text-xs font-semibold uppercase mb-2" style={{ color: 'var(--text-dim)' }}>Data</h3>
        <div className="space-y-1.5">
          {Object.entries(node.data).map(([key, value]) => (
            <div key={key} className="text-sm">
              <span className="font-medium" style={{ color: 'var(--wheat)' }}>{key}:</span>{' '}
              <span style={{ color: 'var(--text)' }}>
                {typeof value === 'object' ? JSON.stringify(value) : String(value)}
              </span>
              {node.provenance[`data.${key}`] && node.provenance[`data.${key}`] !== 'explicit' && (
                <span className="ml-1 text-[10px] italic" style={{ color: 'var(--text-dim)' }}>
                  [{node.provenance[`data.${key}`]}]
                </span>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Children */}
      {node.children.length > 0 && (
        <div className="p-4 border-b" style={{ borderColor: 'var(--border)' }}>
          <h3 className="text-xs font-semibold uppercase mb-2" style={{ color: 'var(--text-dim)' }}>
            Children ({node.children.length})
          </h3>
          <div className="space-y-1">
            {node.children.map(childId => (
              <div key={childId} className="text-sm px-2 py-1 rounded" style={{ background: 'var(--bg)' }}>
                📎 {childId}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Links */}
      {node.links.length > 0 && (
        <div className="p-4 border-b" style={{ borderColor: 'var(--border)' }}>
          <h3 className="text-xs font-semibold uppercase mb-2" style={{ color: 'var(--text-dim)' }}>
            Links ({node.links.length})
          </h3>
          <div className="space-y-1">
            {node.links.map((link, i) => (
              <div key={i} className="text-sm px-2 py-1 rounded flex items-center gap-2" style={{ background: 'var(--bg)' }}>
                <span style={{ color: 'var(--olive)' }}>{link.rel}</span>
                <span style={{ color: 'var(--text-dim)' }}>→</span>
                <span>{link.to}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Provenance */}
      <div className="p-4">
        <h3 className="text-xs font-semibold uppercase mb-2" style={{ color: 'var(--text-dim)' }}>Provenance</h3>
        <div className="space-y-1">
          {Object.entries(node.provenance).map(([path, prov]: [string, unknown]) => (
            <div key={path} className="text-xs flex items-center gap-2">
              <span style={{ color: 'var(--text-dim)' }}>{path}</span>
              <span className={`badge badge-${prov === 'explicit' ? 'approved' : prov === 'inferred' ? 'in_review' : 'draft'}`}>
                {String(prov)}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

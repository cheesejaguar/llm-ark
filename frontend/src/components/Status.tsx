// Archive status: shape + words, never color alone.
import type { ReactElement } from 'react';
import type { ModelSummary, Status } from '../api';

const glyphs: Record<string, ReactElement> = {
  filled: <rect x="1" y="1" width="10" height="10" rx="1" fill="currentColor" />,
  half: (
    <>
      <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="none" stroke="currentColor" />
      <rect x="1.5" y="6" width="9" height="4.5" fill="currentColor" />
    </>
  ),
  dashed: <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="none" stroke="currentColor" strokeDasharray="2 1.6" />,
  hatched: (
    <>
      <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="none" stroke="currentColor" />
      <path d="M2 7 7 2M5 10l5-5M2 10 10 2" stroke="currentColor" strokeWidth="1" />
    </>
  ),
  outline: <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="none" stroke="currentColor" />,
  cross: <path d="M2.2 2.2l7.6 7.6M9.8 2.2 2.2 9.8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />,
  struck: (
    <>
      <rect x="1" y="1" width="10" height="10" rx="1" fill="currentColor" />
      <path d="M3 9 9 3" stroke="var(--paper)" strokeWidth="1.5" />
    </>
  ),
  queue: (
    <>
      <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="none" stroke="currentColor" />
      <path d="M4 6h4" stroke="currentColor" strokeWidth="1.4" />
    </>
  ),
};

export function Glyph({ shape }: { shape: keyof typeof glyphs }) {
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true">
      {glyphs[shape]}
    </svg>
  );
}

export function statusInfo(m: Pick<ModelSummary, 'status' | 'status_detail' | 'progress'>): {
  tone: '' | 'bad' | 'warn' | 'muted';
  shape: keyof typeof glyphs;
  label: string;
} {
  const s: Status = m.status;
  const pct =
    m.progress?.bytes_total && m.progress.bytes_done !== undefined
      ? Math.floor((100 * m.progress.bytes_done) / m.progress.bytes_total)
      : null;
  switch (s) {
    case 'intact':
      return { tone: '', shape: 'filled', label: 'Intact' };
    case 'intact_upstream_gone':
      return { tone: '', shape: 'struck', label: 'Intact · gone from Hugging Face' };
    case 'unverified':
      return { tone: 'warn', shape: 'outline', label: 'Not verified on this server' };
    case 'missing':
      return { tone: 'bad', shape: 'dashed', label: m.status_detail ?? 'Files missing' };
    case 'damaged':
      return { tone: 'bad', shape: 'hatched', label: m.status_detail ?? 'Damaged' };
    case 'downloading': {
      const phase = m.progress?.phase;
      if (phase === 'verifying') return { tone: 'muted', shape: 'half', label: pct !== null ? `Verifying ${pct}%` : 'Verifying' };
      if (phase === 'publishing') return { tone: 'muted', shape: 'half', label: 'Saving' };
      return { tone: 'muted', shape: 'half', label: pct !== null ? `Downloading ${pct}%` : 'Downloading' };
    }
    case 'queued':
      return { tone: 'muted', shape: 'queue', label: 'Queued' };
    case 'verifying':
      return { tone: 'muted', shape: 'half', label: pct !== null ? `Verifying ${pct}%` : 'Verifying' };
    case 'repairing':
      return { tone: 'muted', shape: 'half', label: 'Repairing' };
    case 'exporting':
      return { tone: 'muted', shape: 'half', label: 'Exporting' };
    case 'failed':
      return { tone: 'bad', shape: 'cross', label: 'Download failed' };
    case 'canceled':
      return { tone: 'muted', shape: 'outline', label: 'Download stopped' };
    default:
      return { tone: 'muted', shape: 'outline', label: 'No saved revision' };
  }
}

const SAVED = new Set(['intact', 'intact_upstream_gone', 'unverified', 'missing', 'damaged']);

export function StatusLabel({ model, showBar = false, offline = false }: { model: Pick<ModelSummary, 'status' | 'status_detail' | 'progress'>; showBar?: boolean; offline?: boolean }) {
  const info =
    offline && SAVED.has(model.status)
      ? { tone: 'warn' as const, shape: 'dashed' as const, label: 'Unreachable · share offline' }
      : statusInfo(model);
  const pct =
    model.progress?.bytes_total && model.progress.bytes_done !== undefined
      ? Math.min(100, (100 * model.progress.bytes_done) / model.progress.bytes_total)
      : null;
  return (
    <span className={`status ${info.tone}`}>
      <Glyph shape={info.shape} />
      <span>{info.label}</span>
      {showBar && pct !== null ? (
        <span className="mini-bar" aria-hidden="true">
          <i style={{ width: `${pct}%` }} />
        </span>
      ) : null}
    </span>
  );
}

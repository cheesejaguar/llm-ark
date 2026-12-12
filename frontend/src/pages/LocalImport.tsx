import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import { ErrorNotice, Notice } from '../components/ui';
import { bytes, plural } from '../format';

export interface Collection {
  id: string;
  label: string;
  format: string;
  repo: string | null;
  commit: string | null;
  file_count: number;
  total_bytes: number;
}

export function LocalImport({ available, writable, onMatch }: {
  available: boolean; writable: boolean; onMatch: (item: Collection) => void;
}) {
  const navigate = useNavigate();
  const [results, setResults] = useState<{ items: Collection[]; limited: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [error, setError] = useState<unknown>(null);
  const scan = async () => {
    setBusy('scan');
    setError(null);
    setFilter('');
    try {
      setResults(await api('/api/imports/scan', { method: 'POST' }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };
  const save = async (item: Collection) => {
    setBusy(item.id);
    setError(null);
    try {
      const result = await api<{ job: { id: number } }>('/api/imports', { method: 'POST', body: { id: item.id } });
      navigate('/transfers/' + result.job.id);
    } catch (err) {
      setError(err);
      setBusy(null);
    }
  };
  return (
    <section aria-label="Local collection" className="stack">
      <p className="muted">Scan a read-only folder for Hugging Face caches, Ollama models, LM Studio folders and GGUF files. Your originals stay in place.</p>
      {!available ? (
        <Notice tone="warn" title="Connect a collection first">
          In Unraid, edit the container and map the collection to <code>/import</code> with read-only access. Set <code>LLM_ARK_IMPORT_DIR</code> to <code>/import</code> and apply.
        </Notice>
      ) : (
        <div className="row">
          <button className="btn primary" onClick={scan} disabled={!!busy}>{busy === 'scan' ? 'Scanning…' : results ? 'Scan again' : 'Scan collection'}</button>
          <span className="small muted">Read-only · No network access</span>
        </div>
      )}
      <ErrorNotice error={error} />
      {results ? <>
        <h2 role="status">{plural(results.items.length, 'file set')} found</h2>
        {results.limited ? <Notice tone="warn" title="Scan limit reached">Mount a smaller folder to see the remaining models.</Notice> : null}
        {results.items.length ? <>
          <p className="small">Import offline copies the listed files and verifies them against local hashes. Match on Hub lets you review a full published revision and download missing or changed files.</p>
          <input type="search" aria-label="Filter collection" placeholder="Filter collection" value={filter} onChange={e => setFilter(e.target.value)} />
          <div>{results.items.filter(item => item.label.toLowerCase().includes(filter.toLowerCase())).map(item => (
            <div className="collection-row" key={item.id}>
              <div>
                <strong>{item.label}</strong>
                <p className="muted small">{item.format} · {plural(item.file_count, 'file')} · {bytes(item.total_bytes)}</p>
              </div>
              <div className="row">
                <button className="btn" disabled={!!busy || !writable} onClick={() => save(item)}>{busy === item.id ? 'Queuing…' : 'Import offline'}</button>
                <button className="btn" disabled={!!busy} onClick={() => onMatch(item)}>Match on Hub</button>
              </div>
            </div>
          ))}</div>
        </> : <p>Check the mapped folder and read permissions, then scan again.</p>}
      </> : null}
    </section>
  );
}

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { api, ApiError, type Preview } from '../api';
import { CopyButton, ErrorNotice, Notice, useTitle } from '../components/ui';
import { LocalImport, type Collection } from './LocalImport';
import type { StorageInfo } from './StorageSetup';
import { bytes, dateTime, plural, shortHash } from '../format';

const ACCESS_TEXT: Record<Preview['access'], string> = {
  public: 'Public. No token needed.',
  gated: 'Gated. Your saved token’s account has been granted access.',
  private: 'Private. Readable with your saved token.',
};

export function AddModel({ storage }: { storage: StorageInfo | null }) {
  useTitle('Add model');
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [local, setLocal] = useState(params.get('source') === 'local');
  const [candidate, setCandidate] = useState<Collection | null>(null);
  const [input, setInput] = useState(params.get('repo') ?? '');
  const [revision, setRevision] = useState(params.get('revision') ?? '');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<'lookup' | 'queue' | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController | null>(null);

  const invalidateLookup = () => {
    request.current?.abort();
    setBusy(null);
    setPreview(null);
    setError(null);
  };

  useEffect(() => {
    if (preview || error) resultRef.current?.focus();
  }, [preview, error]);
  // Arriving from Discover with ?lookup=1: resolve right away (still read-only until you confirm).
  useEffect(() => {
    if (params.get('lookup') === '1' && input.trim()) void lookup();
    return () => request.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const lookup = async (e?: FormEvent) => {
    e?.preventDefault();
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy('lookup');
    setError(null);
    setPreview(null);
    try {
      const result = await api<Preview>('/api/resolve', {
        method: 'POST', body: { input, revision: revision || null, import_id: candidate?.id }, signal: controller.signal,
      });
      if (!controller.signal.aborted) setPreview(result);
    } catch (err) {
      if (!controller.signal.aborted) setError(err);
    } finally {
      if (!controller.signal.aborted) setBusy(null);
    }
  };
  const queue = async () => {
    if (!preview) return;
    setBusy('queue');
    setError(null);
    try {
      const r = await api<{ job: { id: number } }>('/api/jobs', { method: 'POST', body: { kind: 'archive', preview_id: preview.preview_id } });
      navigate(`/transfers/${r.job.id}`);
    } catch (err) {
      setError(err);
      if (err instanceof ApiError && err.code === 'preview_expired') setPreview(null);
    } finally {
      setBusy(null);
    }
  };
  const storageBlocked = storage && storage.state !== 'ready' && storage.state !== 'read_only';
  const errorActions =
    error instanceof ApiError && ['gated', 'gated_no_access', 'bad_token', 'repo_not_found'].includes(error.code) ? (
      <Link className="btn" to="/settings#token">
        {error.code === 'bad_token' ? 'Replace token in Settings' : 'Add a token in Settings'}
      </Link>
    ) : error instanceof ApiError && error.code === 'hub_unreachable' ? (
      <button className="btn" onClick={() => lookup()}>
        Try again
      </button>
    ) : undefined;

  return (
    <div className="page-pad narrow stack">
      <div className="stack-sm">
        <h1>Add model</h1>
        <div className="row">
          {['Hugging Face', 'Local collection'].map((label, index) => (
            <button type="button" className={'btn ' + (local === !!index ? 'primary' : 'quiet')} key={label}
              aria-pressed={local === !!index} disabled={busy === 'queue'} onClick={() => {
                if (local === !!index) return;
                invalidateLookup();
                setLocal(!!index);
                setCandidate(null);
              }}>{label}</button>
          ))}
        </div>
      </div>
      {storageBlocked ? (
        <Notice tone="bad" title={storage!.headline}>
          {storage!.detail} You can look models up, but nothing can be queued until the archive is ready.
        </Notice>
      ) : null}
      {local ? <LocalImport available={!!storage?.imports} writable={!!storage?.can_write} onMatch={item => {
        invalidateLookup();
        setCandidate(item);
        setInput(item.repo ?? '');
        setRevision(item.commit ?? '');
        setLocal(false);
      }} /> : <>
      {candidate ? <Notice tone="warn" title="Match against a complete repository">
        {candidate.label} · Look up the published revision to compare files. Only the model ID and revision go to Hugging Face.
      </Notice> : <p className="muted">Save the entire repository at one exact commit, including weights, config, tokenizer, model card and license.</p>}
      <form className="stack" onSubmit={lookup}>
        <div className="form-row">
          <div>
            <label className="field-label" htmlFor="model-input">
              Hugging Face model
            </label>
            <input
              id="model-input"
              ref={inputRef}
              type="text"
              placeholder="owner/name or https://huggingface.co/owner/name"
              value={input}
              disabled={busy === 'queue'}
              onChange={(e) => { invalidateLookup(); setInput(e.target.value); }}
              autoComplete="off"
              spellCheck={false}
              aria-describedby="model-hint"
              autoFocus
            />
          </div>
          <div>
            <label className="field-label" htmlFor="revision-input">
              Branch, tag or commit
            </label>
            <input id="revision-input" type="text" placeholder="main" value={revision} disabled={busy === 'queue'}
              onChange={(e) => { invalidateLookup(); setRevision(e.target.value); }} autoComplete="off" spellCheck={false} />
          </div>
          <button className="btn" type="submit" disabled={!input.trim() || busy !== null}>
            {busy === 'lookup' ? 'Looking up…' : 'Look up'}
          </button>
        </div>
        <p className="hint" id="model-hint">
          Public models need no login. For gated or private models, request access on Hugging Face first, then save a read-only token in Settings.
        </p>
      </form>
      <div ref={resultRef} tabIndex={-1} aria-live="polite" style={{ outline: 'none' }}>
        {error ? <ErrorNotice error={error} actions={errorActions} /> : null}
        {preview ? <PreviewCard p={preview} onQueue={queue} busy={busy === 'queue'} storageBlocked={!!storageBlocked} onCancel={() => { setPreview(null); inputRef.current?.focus(); }} /> : null}
      </div>
      </>}
    </div>
  );
}

function PreviewCard({ p, onQueue, onCancel, busy, storageBlocked }: { p: Preview; onQueue: () => void; onCancel: () => void; busy: boolean; storageBlocked: boolean }) {
  const already = p.duplicate === 'saved';
  const queued = p.duplicate === 'queued';
  return (
    <div className="stack">
      <section className="card stack" aria-labelledby="preview-title">
        <h2 id="preview-title">{p.repo_id}</h2>
        <dl className="facts">
          <dt>Revision</dt>
          <dd>
            <code title={p.resolved_commit}>{shortHash(p.resolved_commit, 12)}</code> <CopyButton value={p.resolved_commit} label="Copy full hash" />
            <div className="hint" style={{ marginTop: 2 }}>
              “{p.requested_ref}” resolved to this commit just now. The download will use exactly this commit, even if “{p.requested_ref}” moves.
            </div>
          </dd>
          <dt>Files</dt>
          <dd>
            {plural(p.file_count, 'file')} · <b>{bytes(p.total_bytes)}</b> estimated · largest {bytes(p.largest_file.size)}
          </dd>
          <dt>License</dt>
          <dd>{p.license ? `${p.license} (declared)` : 'Unknown. The repository declares no license.'}</dd>
          <dt>Access</dt>
          <dd>{ACCESS_TEXT[p.access]}</dd>
          <dt>In your archive</dt>
          <dd>
            {already
              ? 'This exact revision is already saved.'
              : queued
                ? 'This revision is already queued.'
                : p.saved_revisions.length
                  ? `${plural(p.saved_revisions.length, 'other revision')} saved (latest ${shortHash(p.saved_revisions[0].commit)}, ${dateTime(p.saved_revisions[0].published_at)}). This adds a new snapshot beside it.`
                  : 'Not saved yet.'}
          </dd>
          <dt>Saves to</dt>
          <dd>
            <span className="path">{p.target_path}</span>
          </dd>
          {p.reuse && (p.reuse.bytes > 0 || p.reuse.import_bytes > 0) ? <>
            <dt>Reuse</dt>
            <dd>{p.reuse.bytes ? <div>{bytes(p.reuse.bytes)} from earlier revisions · {p.reuse.clone ? 'copy-on-write' : 'separate copies'}</div> : null}
              {p.reuse.import_bytes ? <div>{bytes(p.reuse.import_bytes)} from the collection, subject to hash checks</div> : null}
            </dd>
            <dt>Additional space</dt>
            <dd><strong>{bytes(p.reuse.additional_bytes)} estimated</strong>
              <div className="hint">Unmatched files are downloaded. If cloning fails, allow up to {bytes(p.total_bytes)} plus working space.</div>
            </dd>
          </> : null}
          <dt>Space</dt>
          <dd>{p.space.free_bytes !== null ? `${bytes(p.space.free_bytes)} free on the archive share` : 'Free space unknown'}</dd>
        </dl>
      </section>
      {p.weights.note ? (
        <Notice tone="warn" title="Why this is larger than one model file">
          <p>{p.weights.note}</p>
          {p.weights.variants.length > 1 ? (
            <table className="groups">
              <caption className="visually-hidden">Weight variants by size</caption>
              <tbody>
                {p.weights.variants.slice(0, 6).map((v) => (
                  <tr key={v.name}>
                    <td>
                      {v.name} <span className="muted">({plural(v.files, 'file')})</span>
                    </td>
                    <td className="num">{bytes(v.bytes)}</td>
                  </tr>
                ))}
                {p.weights.variants.length > 6 ? (
                  <tr>
                    <td>{p.weights.variants.length - 6} more variants</td>
                    <td className="num">{bytes(p.weights.variants.slice(6).reduce((n, v) => n + v.bytes, 0))}</td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          ) : null}
        </Notice>
      ) : null}
      {p.space.warnings.map((w) => (
        <Notice key={w} tone={p.space.ok ? 'warn' : 'bad'} title={w} />
      ))}
      <details>
        <summary>All {plural(p.file_count, 'file')}</summary>
        <table className="files">
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col" className="num">
                Size
              </th>
            </tr>
          </thead>
          <tbody>
            {[...p.files].sort((a, b) => b.size - a.size).map((f) => (
              <tr key={f.path}>
                <td className="fname">{f.path}</td>
                <td className="num nowrap">{bytes(f.size)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      <div className="row">
        {already ? (
          <Link className="btn primary" to={`/library/${p.repo_id}?rev=${p.resolved_commit}`}>
            Open in library
          </Link>
        ) : queued && p.active_job_id ? (
          <Link className="btn primary" to={`/transfers/${p.active_job_id}`}>
            Open transfer
          </Link>
        ) : (
          <button className="btn primary" onClick={onQueue} disabled={busy || !p.space.ok || storageBlocked}>
            {busy ? 'Queuing…' : `Archive ${bytes(p.total_bytes)}`}
          </button>
        )}
        <button className="btn" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </div>
  );
}

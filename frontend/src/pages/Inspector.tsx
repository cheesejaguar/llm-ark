import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { api, ApiError, type FileRow, type ModelDetail, type Snapshot } from '../api';
import { BackIcon, CloseIcon } from '../components/icons';
import { IntegrityStrip } from '../components/IntegrityStrip';
import { StatusLabel } from '../components/Status';
import { CopyButton, Dialog, ErrorNotice, Notice, ProgressBar, useAsync, useTitle, useToast } from '../components/ui';
import { ago, bytes, dateTime, duration, plural, rate, shortHash } from '../format';
import { useLive } from '../live';
import { buildLabel } from './LibraryGroups';

const SafeMarkdown = lazy(() => import('../components/SafeMarkdown').then((m) => ({ default: m.SafeMarkdown })));

type Tab = 'overview' | 'files' | 'revisions' | 'provenance' | 'card';
const TABS: { id: Tab; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'files', label: 'Files' },
  { id: 'revisions', label: 'Revisions' },
  { id: 'provenance', label: 'Provenance' },
  { id: 'card', label: 'Model card' },
];

export function Inspector() {
  const { owner = '', name = '' } = useParams();
  const repoId = `${owner}/${name}`;
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const live = useLive();
  const tab = (params.get('tab') as Tab) || 'overview';
  const [refresh, setRefresh] = useState(0);
  const detail = useAsync((signal) => api<ModelDetail>(`/api/models/${repoId}`, { signal }), [repoId, live.libraryTick, refresh]);
  const d = detail.data;
  const revParam = params.get('rev');
  const snap: Snapshot | undefined = d?.snapshots.find((s) => s.commit === revParam) ?? d?.snapshots.find((s) => s.state === 'complete') ?? d?.snapshots[0];
  const files = useAsync<{ files: FileRow[]; verified_at: number | null; method: string | null; origin?: string } | null>(
    (signal) => (snap ? api(`/api/models/${repoId}/snapshots/${snap.commit}/files`, { signal }) : Promise.resolve(null)),
    [repoId, snap?.commit, snap?.verified_at, snap?.verify_result],
  );
  const heading = useRef<HTMLHeadingElement>(null);
  useTitle(name);
  useEffect(() => {
    heading.current?.focus();
  }, [repoId]);

  const listParams = new URLSearchParams(params);
  listParams.delete('tab');
  listParams.delete('rev');
  const listSearch = listParams.toString() ? `?${listParams}` : '';
  const close = () => {
    navigate(`/library${listSearch}`);
    window.setTimeout(() => {
      const link = document.querySelector<HTMLAnchorElement>(`a[data-repo="${CSS.escape(repoId)}"]`);
      link?.focus();
    }, 0);
  };
  const tabHref = (t: Tab) => {
    const next = new URLSearchParams(params);
    if (t === 'overview') next.delete('tab');
    else next.set('tab', t);
    return `${location.pathname}?${next}`;
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing = !!target && (target.closest('input, textarea, select, [contenteditable="true"]') !== null);
      if (e.key === 'Escape' && !typing && !document.querySelector('dialog[open]')) close();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  return (
    <aside className="inspector" aria-labelledby="inspector-title">
      <div className="inspector-inner">
        <Link className="btn quiet back-link" to={`/library${listSearch}`}>
          <BackIcon /> Library
        </Link>
        <div className="inspector-top">
          <div style={{ minWidth: 0 }}>
            <div className="owner">{owner}</div>
            <h2 id="inspector-title" ref={heading} tabIndex={-1}>
              {name}
            </h2>
            {d ? (
              <p className="lineage">
                {d.taxonomy.lab_name} <span aria-hidden="true">›</span> {[d.taxonomy.family, d.taxonomy.version].filter(Boolean).join(' ')}{' '}
                <span aria-hidden="true">›</span> {d.taxonomy.release_label} <span className="muted">· {buildLabel(d)}</span>
              </p>
            ) : null}
          </div>
          <button className="btn quiet close" onClick={close} aria-label="Close details">
            <CloseIcon />
          </button>
        </div>
        {detail.error ? <ErrorNotice error={detail.error} /> : null}
        {!d ? (
          detail.loading ? (
            <p className="muted" aria-busy="true">
              Loading…
            </p>
          ) : null
        ) : (
          <>
            <nav className="tabs" aria-label="Model details">
              {TABS.map((t) => (
                <Link key={t.id} to={tabHref(t.id)} aria-current={tab === t.id ? 'page' : undefined} replace>
                  {t.label}
                </Link>
              ))}
            </nav>
            {tab === 'overview' ? <Overview d={d} snap={snap} files={files.data?.files ?? null} filesError={files.error} onChanged={() => setRefresh((n) => n + 1)} tabHref={tabHref} /> : null}
            {tab === 'files' ? <FilesTab snap={snap} files={files.data?.files ?? null} error={files.error} /> : null}
            {tab === 'revisions' ? <RevisionsTab d={d} onChanged={() => setRefresh((n) => n + 1)} /> : null}
            {tab === 'provenance' ? <ProvenanceTab d={d} snap={snap} /> : null}
            {tab === 'card' ? <CardTab repoId={repoId} snap={snap} /> : null}
          </>
        )}
      </div>
    </aside>
  );
}

function PathText({ value }: { value: string }) {
  const parts = value.split('/');
  return (
    <span className="path">
      {parts.map((p, i) => (
        <span key={i}>
          {i ? '/' : ''}
          {p}
          {i < parts.length - 1 ? <wbr /> : null}
        </span>
      ))}
    </span>
  );
}

function useJob() {
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const run = async (key: string, fn: () => Promise<unknown>, message?: string) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      if (message) toast(message);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  return { busy, error, run, setError };
}

function finding(d: ModelDetail, snap?: Snapshot, offline = false) {
  if (offline && snap)
    return (
      <Notice tone="warn" title="Archive share offline. Files cannot be checked right now.">
        The last verification is shown below. Nothing was changed; once the share is back, Verify offline confirms the files again.
      </Notice>
    );
  if (d.progress && (d.progress.state === 'running' || d.progress.state === 'queued')) return null;
  if (!snap) {
    if (d.last_error)
      return (
        <Notice tone="bad" title={d.last_error.message.split('. ')[0] + '.'} actions={<Link className="btn" to={`/transfers/${d.last_error.job_id}`}>Open transfer</Link>}>
          {d.last_error.message.split('. ').slice(1).join('. ')}
        </Notice>
      );
    return <Notice tone="info" title="No saved revision yet." />;
  }
  if (snap.state === 'missing_on_disk')
    return (
      <Notice tone="bad" title="Snapshot folder missing.">
        The catalog lists this revision, but its folder is not on the archive share. Nothing was deleted by LLM Ark; check the share, or restore from a backup.
      </Notice>
    );
  const c = snap.verify_counts;
  if (snap.verify_result === 'missing' || snap.verify_result === 'damaged') {
    const parts = [c.missing ? plural(c.missing, 'missing file') : null, c.damaged ? plural(c.damaged, 'damaged file') : null].filter(Boolean);
    return (
      <Notice tone="bad" title={`Verification found ${parts.join(' and ')}.`}>
        The other {plural(c.verified ?? 0, 'file')} match their recorded hashes. Repair downloads only the affected files of this same commit, checks them, and swaps
        them in; the copy you have now stays put until the repaired one verifies.
      </Notice>
    );
  }
  if (snap.verify_origin !== 'local' || !snap.verified_at)
    return (
      <Notice tone="warn" title="Not verified on this server yet.">
        This revision was imported from the archive’s own manifests. Run Verify offline to rehash its files here; it needs no internet access.
      </Notice>
    );
  if (d.upstream?.state === 'gone')
    return (
      <Notice tone="ok" title="Archive intact. Gone from Hugging Face.">
        {d.upstream.message}
      </Notice>
    );
  if (d.upstream?.state === 'unreachable') return <Notice tone="ok" title="Archive intact. Hugging Face unreachable." />;
  if (d.upstream?.state === 'newer')
    return (
      <Notice tone="info" title="A newer revision is on Hugging Face.">
        Your saved revision is unchanged. Archive the new one to keep both side by side.
      </Notice>
    );
  return null;
}

function Overview({ d, snap, files, filesError, onChanged, tabHref }: { d: ModelDetail; snap?: Snapshot; files: FileRow[] | null; filesError: unknown; onChanged: () => void; tabHref: (t: Tab) => string }) {
  const job = useJob();
  const live = useLive();
  const active = d.progress && (d.progress.state === 'running' || d.progress.state === 'queued') ? d.progress : null;
  const lp = active?.job_id ? live.progress[active.job_id] : undefined;
  const done = lp?.bytes_done ?? active?.bytes_done ?? 0;
  const total = lp?.bytes_total ?? active?.bytes_total ?? 0;
  const problems = snap ? (snap.verify_counts.missing ?? 0) + (snap.verify_counts.damaged ?? 0) : 0;
  const offline = filesError instanceof ApiError && filesError.code === 'storage_unavailable';
  const startJob = (kind: string) =>
    job.run(kind, async () => {
      if (!snap) return;
      await api<{ job: { id: number } }>('/api/jobs', { method: 'POST', body: { kind, repo_id: d.repo_id, commit: snap.commit } });
      onChanged();
    }, kind === 'verify' ? 'Verification queued. Follow it in Transfers.' : 'Repair queued. Follow it in Transfers.');
  const checkUpstream = () =>
    job.run('check', async () => {
      await api(`/api/models/${d.repo_id}/check-upstream`, { method: 'POST' });
      onChanged();
    });
  const checkedLabel = snap?.verified_at
    ? `${snap.verify_origin === 'local' ? 'Full rehash' : 'Recorded check'} ${ago(snap.verified_at)}`
    : 'Not verified here';
  return (
    <div className="stack">
      {finding(d, snap, offline) ?? (
        <div>
          <StatusLabel model={d} />
        </div>
      )}
      {active ? (
        <div className="stack-sm">
          <div className="row small">
            <span>
              {active.phase === 'verifying' ? 'Verifying' : active.state === 'queued' ? 'Queued' : 'Downloading'} · {bytes(done)}
              {total ? ` of ${bytes(total)}` : ''}
              {rate(lp?.rate_bps ?? active.rate_bps) ? ` · ${rate(lp?.rate_bps ?? active.rate_bps)}` : ''}
              {duration(lp?.eta_seconds ?? active.eta_seconds) ? ((lp?.eta_seconds ?? active.eta_seconds ?? 0) < 60 ? ' · less than a minute left' : ` · about ${duration(lp?.eta_seconds ?? active.eta_seconds)} left`) : ''}
            </span>
            <span className="spacer" />
            <Link to={`/transfers/${active.job_id}`}>Open transfer</Link>
          </div>
          {total ? <ProgressBar value={done} max={total} label={`${d.name} progress`} /> : null}
        </div>
      ) : null}
      {snap && files ? <IntegrityStrip files={files} checkedLabel={checkedLabel} filesHref={tabHref('files') + (problems ? '&problems=1' : '')} /> : null}
      {filesError && !offline ? <ErrorNotice error={filesError} /> : null}
      <ErrorNotice error={job.error} />
      {snap ? (
        <div className="actions">
          {problems ? (
            <button className="btn primary" onClick={() => startJob('repair')} disabled={!!job.busy || !!active}>
              {job.busy === 'repair' ? 'Starting…' : `Repair ${plural(problems, 'file')}`}
            </button>
          ) : null}
          <button className={`btn ${problems ? '' : 'primary'}`} onClick={() => startJob('verify')} disabled={!!job.busy || !!active}>
            {job.busy === 'verify' ? 'Queuing…' : 'Verify offline'}
          </button>
          <button className="btn" onClick={checkUpstream} disabled={!!job.busy}>
            {job.busy === 'check' ? 'Checking…' : 'Check for new revision'}
          </button>
          {d.upstream?.state === 'newer' ? (
            <Link className="btn" to={`/add?repo=${encodeURIComponent(d.repo_id)}`}>
              Archive new revision
            </Link>
          ) : null}
        </div>
      ) : d.last_error ? (
        <div className="actions">
          <Link className="btn primary" to={`/transfers/${d.last_error.job_id}`}>
            Retry download
          </Link>
        </div>
      ) : null}
      {snap ? (
        <dl className="facts">
          <dt>Saved revision</dt>
          <dd>
            <code title={snap.commit}>{shortHash(snap.commit)}</code>
            {snap.requested_ref && snap.requested_ref !== snap.commit ? <> from <code>{snap.requested_ref}</code></> : null} <CopyButton value={snap.commit} label="Copy full hash" />
          </dd>
          <dt>Size</dt>
          <dd>
            {bytes(snap.bytes)} · {plural(snap.files, 'file')}
          </dd>
          <dt>License</dt>
          <dd>{snap.license ?? d.license ?? 'Unknown'}{snap.license || d.license ? ' (declared by the publisher)' : ''}</dd>
          <dt>Last verified</dt>
          <dd>
            {snap.verified_at ? `${dateTime(snap.verified_at)} · ${snap.verify_origin === 'local' ? 'full rehash on this server' : 'recorded in the archive, not on this server'}` : 'Never on this server'}
          </dd>
          <dt>Hugging Face</dt>
          <dd>{d.upstream?.checked_at ? `${d.upstream.message ?? d.upstream.state} Checked ${ago(d.upstream.checked_at)}.` : 'Not checked yet.'}</dd>
          <dt>Local path</dt>
          <dd>
            <PathText value={snap.payload_path} /> <CopyButton value={snap.payload_path} label="Copy path" />
          </dd>
        </dl>
      ) : null}
      {d.siblings.length ? (
        <section className="stack-sm" aria-label="Other builds of this release">
          <h3>Other builds of {d.taxonomy.release_id} in your archive</h3>
          <ul className="siblings">
            {d.siblings.map((s) => (
              <li key={s.repo_id}>
                <Link to={`/library/${s.repo_id}`}>{s.repo_id}</Link>
                <span className="muted">
                  {' '}
                  · {s.quant_kind === 'original' ? 'original weights' : [s.quant_kind, ...s.quant_levels.filter((l) => l !== s.quant_kind).slice(0, 3)].join(' ')} · {bytes(s.bytes)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {d.snapshots.length > 1 ? (
        <p className="small muted">
          {plural(d.snapshots.length, 'revision')} saved. <Link to={tabHref('revisions')}>See all revisions</Link>
        </p>
      ) : null}
    </div>
  );
}

function FilesTab({ snap, files, error }: { snap?: Snapshot; files: FileRow[] | null; error: unknown }) {
  const [params, setParams] = useSearchParams();
  const onlyProblems = params.get('problems') === '1';
  if (!snap) return <p className="muted">No saved revision.</p>;
  if (error) return <ErrorNotice error={error} />;
  if (!files) return <p className="muted">Loading files…</p>;
  const problems = files.filter((f) => f.status !== 'verified' && f.status !== 'unchecked');
  const shown = onlyProblems ? problems : files;
  return (
    <div className="stack">
      <div className="row small">
        <span>
          {plural(files.length, 'file')} at <code>{shortHash(snap.commit)}</code> · {bytes(snap.bytes)}
        </span>
        <span className="spacer" />
        {problems.length ? (
          <label className="row small">
            <input
              type="checkbox"
              checked={onlyProblems}
              onChange={(e) => {
                const next = new URLSearchParams(params);
                if (e.target.checked) next.set('problems', '1');
                else next.delete('problems');
                setParams(next, { replace: true });
              }}
            />{' '}
            Only problems ({problems.length})
          </label>
        ) : null}
      </div>
      <table className="files">
        <caption className="visually-hidden">Files in this revision with verification status</caption>
        <thead>
          <tr>
            <th scope="col">Status</th>
            <th scope="col">File</th>
            <th scope="col" className="num">
              Size
            </th>
          </tr>
        </thead>
        <tbody>
          {shown.map((f) => (
            <tr key={f.path} id={`file-${f.path}`} className={f.status !== 'verified' && f.status !== 'unchecked' ? 'problem' : undefined}>
              <td className="nowrap">{f.status === 'verified' ? 'Verified' : f.status === 'unchecked' ? 'Not checked' : f.status === 'missing' ? 'Missing' : 'Damaged'}</td>
              <td>
                <div className="fname">{f.path}</div>
                {f.reason ? <div className="xs muted">{f.reason}</div> : null}
                {f.sha256 ? <div className="hash">sha256 {f.sha256}</div> : null}
              </td>
              <td className="num nowrap">{bytes(f.size)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RevisionsTab({ d, onChanged }: { d: ModelDetail; onChanged: () => void }) {
  const job = useJob();
  const [removing, setRemoving] = useState<Snapshot | null>(null);
  const [purging, setPurging] = useState<ModelDetail['quarantined'][number] | null>(null);
  const [purgeText, setPurgeText] = useState('');
  const toast = useToast();
  const quarantine = (s: Snapshot) =>
    job.run('q', async () => {
      await api(`/api/models/${d.repo_id}/snapshots/${s.commit}/quarantine`, { method: 'POST', body: { confirm_commit: s.commit } });
      setRemoving(null);
      onChanged();
      toast(`Moved ${shortHash(s.commit)} to quarantine. You can restore it.`);
    });
  const restore = (id: number) =>
    job.run('r', async () => {
      await api(`/api/quarantine/${id}/restore`, { method: 'POST' });
      onChanged();
    }, 'Revision restored');
  const purge = () =>
    job.run('p', async () => {
      if (!purging) return;
      await api(`/api/quarantine/${purging.id}/purge`, { method: 'POST', body: { confirm: purgeText } });
      setPurging(null);
      setPurgeText('');
      onChanged();
    }, 'Permanently deleted');
  const expected = purging ? `${d.repo_id}@${purging.commit_sha.slice(0, 7)}` : '';
  return (
    <div className="stack">
      <div className="actions">
        <Link className="btn" to={`/add?repo=${encodeURIComponent(d.repo_id)}`}>
          Archive new revision
        </Link>
      </div>
      <p className="small muted">Each revision is a separate, complete snapshot. Archiving a new one never changes an older one.</p>
      <ErrorNotice error={job.error} />
      <div className="revlist">
        {d.snapshots.map((s) => (
          <div className="revrow" key={s.commit}>
            <div>
              <code>{shortHash(s.commit)}</code>
              {s.requested_ref && s.requested_ref !== s.commit ? <span className="muted"> · {s.requested_ref}</span> : null}
              <span className="muted"> · saved {dateTime(s.published_at)}</span>
            </div>
            <div className="num">{bytes(s.bytes)}</div>
            <div className="small muted" style={{ gridColumn: '1 / -1' }}>
              {s.verify_result === 'intact' && s.verify_origin === 'local'
                ? `Verified ${ago(s.verified_at)} (full rehash)`
                : s.verify_result === 'missing' || s.verify_result === 'damaged'
                  ? `Last check: ${s.verify_counts.missing ?? 0} missing, ${s.verify_counts.damaged ?? 0} damaged`
                  : 'Not verified on this server'}
            </div>
            <div className="actions">
              <Link className="btn small" to={`?tab=overview&rev=${s.commit}`}>
                Inspect
              </Link>
              <button className="btn small quiet danger" onClick={() => setRemoving(s)}>
                Move to quarantine…
              </button>
            </div>
          </div>
        ))}
      </div>
      {d.quarantined.length ? (
        <section className="stack-sm" aria-label="Quarantine">
          <h3>In quarantine</h3>
          <p className="small muted">Kept on the same share until you purge them. Nothing is pruned automatically.</p>
          <div className="revlist">
            {d.quarantined.map((q) => (
              <div className="revrow" key={q.id}>
                <div>
                  <code>{shortHash(q.commit_sha)}</code> <span className="muted">· {q.reason} · {dateTime(q.created_at)}</span>
                </div>
                <div className="num">{q.bytes ? bytes(q.bytes) : ''}</div>
                <div className="actions">
                  {q.reason === 'removed by user' ? (
                    <button className="btn small" onClick={() => restore(q.id)} disabled={!!job.busy}>
                      Restore
                    </button>
                  ) : null}
                  <button className="btn small danger" onClick={() => setPurging(q)}>
                    Delete permanently…
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}
      <Dialog open={!!removing} title="Move this revision to quarantine?" onClose={() => setRemoving(null)}>
        {removing ? (
          <>
            <dl className="facts">
              <dt>Model</dt>
              <dd>{d.repo_id}</dd>
              <dt>Revision</dt>
              <dd>
                <code>{removing.commit}</code>
              </dd>
              <dt>Size</dt>
              <dd>
                {bytes(removing.bytes)} · {plural(removing.files, 'file')}
              </dd>
            </dl>
            {d.upstream?.state === 'gone' ? (
              <Notice tone="warn" title="Hugging Face no longer lists this model.">
                This may be the only copy anywhere. Quarantine keeps it on the share until you purge it, but make sure you have another backup first.
              </Notice>
            ) : null}
            <p className="small">
              The folder moves to <code>.llm-ark/quarantine/</code> on the same share. Nothing is deleted and space is not freed until you purge it. You can restore it
              any time before then.
            </p>
            <div className="dialog-actions">
              <button className="btn" onClick={() => setRemoving(null)}>
                Keep it
              </button>
              <button className="btn danger primary" onClick={() => quarantine(removing)} disabled={!!job.busy}>
                Move to quarantine
              </button>
            </div>
          </>
        ) : null}
      </Dialog>
      <Dialog open={!!purging} title="Delete permanently?" onClose={() => { setPurging(null); setPurgeText(''); }}>
        {purging ? (
          <>
            <p>
              This permanently deletes the quarantined copy of <code>{purging.commit_sha}</code>. It cannot be undone. Only the quarantine folder is touched.
            </p>
            <div>
              <label className="field-label" htmlFor="purge-confirm">
                Type <code>{expected}</code> to confirm
              </label>
              <input id="purge-confirm" type="text" value={purgeText} onChange={(e) => setPurgeText(e.target.value)} autoComplete="off" spellCheck={false} />
            </div>
            <div className="dialog-actions">
              <button className="btn" onClick={() => setPurging(null)}>
                Cancel
              </button>
              <button className="btn danger primary" onClick={purge} disabled={purgeText.trim() !== expected || !!job.busy}>
                Delete permanently
              </button>
            </div>
          </>
        ) : null}
      </Dialog>
    </div>
  );
}

function ProvenanceTab({ d, snap }: { d: ModelDetail; snap?: Snapshot }) {
  if (!snap) return <p className="muted">No saved revision.</p>;
  const runtimePath = snap.payload_path;
  return (
    <div className="stack">
      <dl className="facts">
        <dt>Source</dt>
        <dd>
          Hugging Face model <a href={`https://huggingface.co/${d.repo_id}/tree/${snap.commit}`} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">{d.repo_id}</a>
        </dd>
        <dt>Commit</dt>
        <dd>
          <code style={{ overflowWrap: 'anywhere' }}>{snap.commit}</code>
        </dd>
        <dt>Requested</dt>
        <dd>{snap.requested_ref ?? '—'}{snap.resolved_at ? `, resolved ${dateTime(snap.resolved_at)}` : ''}</dd>
        <dt>Saved</dt>
        <dd>{dateTime(snap.published_at)}</dd>
        <dt>License</dt>
        <dd>{snap.license ?? 'Unknown'}{snap.license ? ', as declared by the publisher. LLM Ark’s own MIT license does not apply to archived models.' : ''}</dd>
        <dt>Checked upstream</dt>
        <dd>At download time, every file’s size and the Hub’s own hash (LFS SHA-256 or git blob ID) for this commit.</dd>
        <dt>Checked locally</dt>
        <dd>
          {snap.verified_at ? `${dateTime(snap.verified_at)}: every byte read back from disk and hashed (SHA-256 and git blob ID).` : 'Not yet on this server.'}
        </dd>
        <dt>Manifest</dt>
        <dd>
          <PathText value={`${snap.path}/llm-ark.json`} />
        </dd>
      </dl>
      <GroupingEditor d={d} />
      <p className="small muted">A checksum match proves the files are exactly what was published at this commit. It does not prove the model works, is safe, or runs in your software.</p>
      <section className="stack-sm">
        <h3>Use or copy it elsewhere</h3>
        <p className="small">Point your runtime at the model folder; it is a normal Hugging Face snapshot:</p>
        <div className="row">
          <PathText value={runtimePath} />
          <CopyButton value={runtimePath} label="Copy path" />
        </div>
        <p className="small">
          To copy it to another disk, copy the whole snapshot folder including hidden files (<code>cp -a</code> or <code>rsync -a</code>), then verify the copy offline
          there. Large models are never streamed through the browser.
        </p>
      </section>
    </div>
  );
}

const SOURCE_TEXT: Record<string, string> = {
  hub: 'from the base model the publisher declared on Hugging Face',
  card: 'from the base model declared in the archived model card',
  name: 'from the repository name',
  manual: 'set by you',
};

function GroupingEditor({ d }: { d: ModelDetail }) {
  const t = d.taxonomy;
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ lab: t.lab, family: t.family, version: t.version, release_label: t.release_label });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const save = async (reset = false) => {
    setBusy(true);
    setError(null);
    try {
      await api(`/api/models/${d.repo_id}/grouping`, reset ? { method: 'DELETE' } : { method: 'PUT', body: form });
      toast(reset ? 'Grouping set back to automatic' : 'Grouping saved');
      setOpen(false);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="stack-sm" aria-labelledby="grouping-h">
      <h3 id="grouping-h">Grouping in the library</h3>
      <p className="small">
        {t.lab_name} › {[t.family, t.version].filter(Boolean).join(' ')} › {t.release_label}, grouped {SOURCE_TEXT[t.source] ?? 'automatically'}.
        {t.base_relation === 'quantized' ? ` Filed as a ${t.quant_kind} build of ${t.release_id}.` : ''}
        {t.base_relation === 'finetune' ? ` A fine-tune of a model in this family; kept as its own release.` : ''}
      </p>
      {open ? (
        <form
          className="stack-sm"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          {(
            [
              ['lab', 'Lab (Hugging Face account)'],
              ['family', 'Family'],
              ['version', 'Version'],
              ['release_label', 'Release'],
            ] as const
          ).map(([key, label]) => (
            <div key={key}>
              <label className="field-label" htmlFor={`g-${key}`}>
                {label}
              </label>
              <input id={`g-${key}`} type="text" value={form[key]} maxLength={96} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
            </div>
          ))}
          <ErrorNotice error={error} />
          <div className="row">
            <button className="btn primary" type="submit" disabled={busy}>
              Save grouping
            </button>
            <button className="btn" type="button" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="row">
          <button className="btn small" onClick={() => setOpen(true)}>
            Change grouping…
          </button>
          {t.source === 'manual' ? (
            <button className="btn small quiet" onClick={() => save(true)} disabled={busy}>
              Use automatic grouping
            </button>
          ) : null}
        </div>
      )}
    </section>
  );
}

function CardTab({ repoId, snap }: { repoId: string; snap?: Snapshot }) {
  const readme = useAsync<string | null>(
    (signal) => (snap ? api<string>(`/api/models/${repoId}/snapshots/${snap.commit}/readme`, { signal }) : Promise.resolve(null)),
    [repoId, snap?.commit],
  );
  if (!snap) return <p className="muted">No saved revision.</p>;
  if (readme.error) return <ErrorNotice error={readme.error} />;
  if (readme.data === null) return <p className="muted">Loading…</p>;
  return (
    <div className="stack-sm">
      <p className="xs muted">From the archived README.md at {shortHash(snap.commit)}. Shown as text: no remote images or embedded content are loaded.</p>
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <SafeMarkdown text={readme.data} />
      </Suspense>
    </div>
  );
}

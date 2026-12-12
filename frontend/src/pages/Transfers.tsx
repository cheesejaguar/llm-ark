import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, type Job } from '../api';
import { BackIcon } from '../components/icons';
import { Dialog, ErrorNotice, Notice, ProgressBar, useAsync, useTitle, useToast } from '../components/ui';
import { ago, bytes, dateTime, duration, plural, rate, shortHash } from '../format';
import { useLive } from '../live';

const KIND: Record<Job['kind'], string> = { archive: 'Download', verify: 'Verify offline', repair: 'Repair', export: 'Export' };
const PHASE: Record<string, string> = {
  starting: 'Starting',
  resolving: 'Resolving',
  preparing: 'Preparing',
  downloading: 'Downloading',
  verifying: 'Verifying',
  copying: 'Copying',
  publishing: 'Saving',
  done: 'Done',
};

function jobLine(j: Job, liveBytes?: number, liveTotal?: number | null, liveRate?: number | null, liveEta?: number | null) {
  const done = liveBytes ?? j.bytes_done;
  const total = liveTotal ?? j.bytes_total;
  if (j.state === 'queued') return j.waiting_for ? `Waiting: ${j.waiting_for}` : 'Queued. Transfers run one at a time.';
  if (j.state === 'running') {
    const parts = [PHASE[j.phase ?? 'starting'] ?? j.phase, total ? `${bytes(done)} of ${bytes(total)}` : null];
    const r = rate(liveRate ?? j.rate_bps);
    if (r) parts.push(r);
    const etaSeconds = liveEta ?? j.eta_seconds;
    const eta = duration(etaSeconds);
    if (eta) parts.push(etaSeconds !== null && etaSeconds !== undefined && etaSeconds < 60 ? 'less than a minute left' : `about ${eta} left`);
    return parts.filter(Boolean).join(' · ');
  }
  if (j.state === 'succeeded') return `Finished ${ago(j.finished_at)}`;
  if (j.state === 'canceled') return `Stopped ${ago(j.finished_at)}. Downloaded data is kept for resume.`;
  return j.error_message ?? 'Failed.';
}

export function Transfers() {
  useTitle('Transfers');
  const live = useLive();
  const jobs = useAsync((signal) => api<{ jobs: Job[]; storage: { state: string; headline: string } }>('/api/jobs', { signal }), [live.jobsTick]);
  const list = jobs.data?.jobs ?? [];
  const active = list.filter((j) => j.state === 'running' || j.state === 'queued');
  const past = list.filter((j) => j.state !== 'running' && j.state !== 'queued');
  return (
    <div className="page-pad stack" style={{ maxWidth: 980 }}>
      <div className="page-head">
        <h1>Transfers</h1>
        <span className="sum">{active.length ? `${active.length} active` : 'Nothing running'}</span>
      </div>
      <p className="small muted">One transfer runs at a time so spinning disks write sequentially. Closing the browser does not stop a transfer.</p>
      <ErrorNotice error={jobs.error} />
      {active.length ? <JobList jobs={active} title="Active" /> : null}
      {past.length ? <JobList jobs={past} title="Recent" /> : null}
      {!jobs.loading && !list.length ? (
        <div className="empty" style={{ padding: 0 }}>
          <h2>No transfers yet</h2>
          <p className="muted">Downloads, verifications, repairs and exports show up here with their progress and logs.</p>
          <div>
            <Link className="btn primary" to="/add">
              Add model
            </Link>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function JobList({ jobs, title }: { jobs: Job[]; title: string }) {
  const live = useLive();
  return (
    <section className="stack-sm" aria-label={title}>
      <h2 className="small" style={{ fontSize: 'var(--t-sm)', color: 'var(--ink-2)' }}>
        {title}
      </h2>
      <div className="jobs">
        {jobs.map((j) => {
          const p = live.progress[j.id];
          const total = p?.bytes_total ?? j.bytes_total ?? 0;
          const done = p?.bytes_done ?? j.bytes_done;
          return (
            <div className="job" key={j.id}>
              <div style={{ minWidth: 0 }}>
                <Link className="job-title" to={`/transfers/${j.id}`}>
                  {j.repo_id}
                </Link>
                <div className="job-meta">
                  {j.requested_ref === ':local:' ? 'Local import' : KIND[j.kind]}
                  {j.commit_sha ? <> · <code>{shortHash(j.commit_sha)}</code></> : null} · {jobLine(j, p?.bytes_done, p?.bytes_total, p?.rate_bps, p?.eta_seconds)}
                </div>
              </div>
              <div className={`job-meta ${j.state === 'failed' ? '' : ''}`} style={j.state === 'failed' ? { color: 'var(--bad)', fontWeight: 600 } : undefined}>
                {j.state === 'failed' ? 'Failed' : j.state === 'succeeded' ? 'Done' : j.state === 'canceled' ? 'Stopped' : j.state === 'running' ? 'Running' : 'Queued'}
              </div>
              {j.state === 'running' && total ? <ProgressBar value={done} max={total} label={`${j.repo_id} progress`} /> : null}
            </div>
          );
        })}
      </div>
    </section>
  );
}

interface JobFile {
  path: string;
  size: number;
  bytes_done: number;
  state: string;
}

export function TransferDetail() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const live = useLive();
  const toast = useToast();
  const [tick, setTick] = useState(0);
  const job = useAsync((signal) => api<Job>(`/api/jobs/${id}`, { signal }), [id, live.jobsTick, tick]);
  const j = job.data;
  const running = j?.state === 'running' || j?.state === 'queued';
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setTick((n) => n + 1), 3000);
    return () => window.clearInterval(t);
  }, [running]);
  const files = useAsync((signal) => api<{ files: JobFile[] }>(`/api/jobs/${id}/files`, { signal }), [id, tick, j?.state]);
  const log = useAsync((signal) => api<{ lines: { id: number; ts: number; level: string; message: string }[] }>(`/api/jobs/${id}/log`, { signal }), [id, tick, j?.state]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  useTitle(j ? `${j.requested_ref === ':local:' ? 'Local import' : KIND[j.kind]}: ${j.repo_id}` : 'Transfer');
  const act = async (key: string, path: string, message: string) => {
    setBusy(key);
    setError(null);
    try {
      await api(path, { method: 'POST' });
      toast(message);
      setTick((n) => n + 1);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  const p = j?.state === 'running' ? live.progress[j.id] : undefined;
  const libraryPath = j ? `/library/${j.repo_id}${j.commit_sha ? `?rev=${j.commit_sha}` : ''}` : '/library';
  const total = p?.bytes_total ?? j?.bytes_total ?? 0;
  const done = p?.bytes_done ?? j?.bytes_done ?? 0;
  const fileList = files.data?.files ?? [];
  const doneFiles = fileList.filter((f) => f.state === 'done').length;
  return (
    <div className="page-pad stack" style={{ maxWidth: 980 }}>
      <div>
        <Link className="btn quiet" to="/transfers" style={{ marginLeft: -8 }}>
          <BackIcon /> Transfers
        </Link>
      </div>
      <ErrorNotice error={job.error} />
      {j ? (
        <>
          <div className="stack-sm">
            <h1 style={{ overflowWrap: 'anywhere' }}>{j.repo_id}</h1>
            <p className="muted small">
              {j.requested_ref === ':local:' ? 'Local import' : KIND[j.kind]}
              {j.commit_sha ? <> of <code>{j.commit_sha}</code></> : null}
              {j.requested_ref && j.requested_ref !== ':local:' && j.requested_ref !== j.commit_sha ? <> from <code>{j.requested_ref}</code></> : null} · queued {dateTime(j.created_at)}
              {j.attempts ? ` · attempt ${j.attempts + 1}` : ''}
            </p>
          </div>
          <div className="stack-sm" role="status" aria-live="polite">
            <div className="row">
              <span>{jobLine(j, p?.bytes_done, p?.bytes_total, p?.rate_bps, p?.eta_seconds)}</span>
            </div>
            {j.state === 'running' && total ? <ProgressBar value={done} max={total} label="Transfer progress" /> : null}
            {running && j.kind === 'archive' && j.requested_ref !== ':local:' ? (
              <p className="small muted">Stop keeps the downloaded data in staging, so Retry download resumes. Closing the browser does not stop the transfer.</p>
            ) : null}
          </div>
          {j.state === 'failed' ? (
            <Notice tone="bad" title={j.error_message?.split('. ')[0] + '.'}>
              {j.error_message?.split('. ').slice(1).join('. ')}
            </Notice>
          ) : null}
          {j.state === 'succeeded' && j.kind === 'verify' && j.result ? <VerifyResult result={j.result as never} libraryPath={libraryPath} /> : null}
          {j.state === 'succeeded' && j.kind !== 'verify' ? (
            <Notice tone="ok" title={j.kind === 'archive' ? 'Saved and verified.' : j.kind === 'repair' ? 'Repaired and verified.' : 'Exported and verified.'}>
              {j.kind === 'archive' || j.kind === 'repair' ? (
                <>
                  {j.requested_ref === ':local:' ? <p>Local file hashes match. Repository completeness is unknown.</p> : null}
                  {Number(j.result?.cloned_bytes) > 0 ? <p>{bytes(Number(j.result?.cloned_bytes))} shared by copy-on-write.</p> : null}
                  {Number(j.result?.copied_bytes) > 0 ? <p>{bytes(Number(j.result?.copied_bytes))} copied into staging.</p> : null}
                  <Link to={libraryPath}>Open in library</Link>
                </>
              ) : (
                <span>Copied to <code>{String(j.result?.export_name ?? 'the export folder')}</code> and rehashed there.</span>
              )}
            </Notice>
          ) : null}
          <ErrorNotice error={error} />
          <div className="actions">
            {running ? (
              <button className="btn" onClick={() => act('cancel', `/api/jobs/${j.id}/cancel`, j.state === 'queued' ? 'Removed from the queue' : 'Stopping…')} disabled={!!busy}>
                {j.state === 'queued' ? 'Remove from queue' : 'Stop'}
              </button>
            ) : null}
            {j.state === 'failed' || j.state === 'canceled' ? (
              <button className="btn primary" onClick={() => act('retry', `/api/jobs/${j.id}/retry`, 'Queued again')} disabled={!!busy}>
                {j.kind === 'archive' ? 'Retry download' : 'Retry'}
              </button>
            ) : null}
            {(j.state === 'failed' || j.state === 'canceled') && j.kind === 'archive' && j.bytes_done > 0 ? (
              <button className="btn danger" onClick={() => setConfirmDiscard(true)} disabled={!!busy}>
                Discard partial download
              </button>
            ) : null}
            {j.state === 'succeeded' ? (
              <button className="btn" onClick={() => navigate(libraryPath)}>
                Open in library
              </button>
            ) : null}
          </div>
          {fileList.length ? (
            <section className="stack-sm" aria-label="Files">
              <h2 style={{ fontSize: 'var(--t-md)' }}>
                Files <span className="muted small">({doneFiles} of {plural(fileList.length, 'file')} on disk)</span>
              </h2>
              <table className="files">
                <thead>
                  <tr>
                    <th scope="col">File</th>
                    <th scope="col">State</th>
                    <th scope="col" className="num">
                      Progress
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {fileList.map((f) => (
                    <tr key={f.path}>
                      <td className="fname">{f.path}</td>
                      <td className="nowrap">{f.state === 'done' ? 'On disk' : f.state === 'partial' ? (f.bytes_done ? 'Partial' : 'Starting') : 'Waiting'}</td>
                      <td className="num nowrap">
                        {f.state === 'done' ? bytes(f.size) : `${bytes(f.bytes_done)} of ${bytes(f.size)}`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ) : null}
          <section className="stack-sm" aria-label="Log">
            <h2 style={{ fontSize: 'var(--t-md)' }}>Log</h2>
            <div className="log" role="log" tabIndex={0} aria-label="Job log, secrets redacted">
              {(log.data?.lines ?? []).map((l) => (
                <div key={l.id} className={l.level}>
                  {new Date(l.ts * 1000).toLocaleTimeString()} {l.message}
                </div>
              ))}
            </div>
          </section>
          <Dialog open={confirmDiscard} title="Discard the partial download?" onClose={() => setConfirmDiscard(false)}>
            <p>
              This deletes {bytes(j.bytes_done)} of downloaded data for <code>{shortHash(j.commit_sha)}</code> from the staging area. A later retry starts from zero.
              Saved models are not touched.
            </p>
            <div className="dialog-actions">
              <button className="btn" onClick={() => setConfirmDiscard(false)}>
                Keep it
              </button>
              <button
                className="btn danger primary"
                onClick={async () => {
                  await act('discard', `/api/jobs/${j.id}/discard-partial`, 'Partial download discarded');
                  setConfirmDiscard(false);
                }}
              >
                Discard
              </button>
            </div>
          </Dialog>
        </>
      ) : null}
    </div>
  );
}

function VerifyResult({ result, libraryPath }: { result: { verify: { ok: boolean; verified: number; missing: number; damaged: number; bytes_hashed: number } }; libraryPath: string }) {
  const v = result.verify;
  if (v.ok)
    return (
      <Notice tone="ok" title={`Archive intact. ${plural(v.verified, 'file')} match their recorded hashes.`}>
        {bytes(v.bytes_hashed)} read and rehashed. <Link to={libraryPath}>Open in library</Link>
      </Notice>
    );
  const parts = [v.missing ? plural(v.missing, 'missing file') : null, v.damaged ? plural(v.damaged, 'damaged file') : null].filter(Boolean);
  return (
    <Notice tone="bad" title={`Verification found ${parts.join(' and ')}.`}>
      {plural(v.verified, 'other file')} match. <Link to={`${libraryPath}&tab=files&problems=1`}>Show the problem files</Link>
    </Notice>
  );
}

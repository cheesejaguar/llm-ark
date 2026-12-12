import { useState } from 'react';
import { api } from '../api';
import { CheckIcon, WarnIcon, XCircleIcon } from '../components/icons';
import { Dialog, ErrorNotice, useAsync, useTitle } from '../components/ui';
import { bytes, date } from '../format';

export interface StorageInfo {
  state: string;
  headline: string;
  detail: string;
  path: string;
  mounted: boolean;
  uid?: number;
  gid?: number;
  appdata_writable?: boolean;
  imports?: boolean;
  mapping_ok?: boolean;
  can_enroll?: boolean;
  permissions_ok?: boolean;
  writable: boolean;
  readable: boolean;
  fs_type: string | null;
  mount_point: string | null;
  total_bytes: number | null;
  free_bytes: number | null;
  archive_id: string | null;
  expected_id: string | null;
  label: string | null;
  created_at: string | null;
  existing_snapshots: number | null;
  can_read: boolean;
  can_write: boolean;
  network_fs: boolean;
  unraid_user_share: boolean;
  catalog_backups?: { name: string; bytes: number; at: number }[];
  config_fs?: string | null;
  config_fs_warning?: string | null;
  export?: { path: string; available: boolean; mounted: boolean } | null;
  orphan_staging?: string[];
  demo?: boolean;
}

function Mark({ tone }: { tone: 'ok' | 'bad' | 'warn' }) {
  return <span className={`mark ${tone}`}>{tone === 'ok' ? <CheckIcon /> : tone === 'bad' ? <XCircleIcon /> : <WarnIcon />}</span>;
}

export function StorageChecks({ info }: { info: StorageInfo }) {
  const mountedOk = (info.mapping_ok ?? info.mounted) && info.state !== 'not_mounted';
  const existing = !!info.archive_id;
  return (
    <dl className="checks">
      <div className="check">
        <dt>
          <Mark tone={mountedOk ? 'ok' : 'bad'} />
          Share mounted
        </dt>
        <dd>{mountedOk ? `${info.path} is a mounted share.` : info.detail}</dd>
      </div>
      {info.uid !== undefined ? <div className="check">
        <dt><Mark tone={info.appdata_writable ? 'ok' : 'bad'} />Appdata access</dt>
        <dd>UID {info.uid} · GID {info.gid} · {info.appdata_writable ? 'Catalog writable' : 'Check appdata ownership and write permissions'}</dd>
      </div> : null}
      <div className="check">
        <dt>
          <Mark tone={info.readable ? 'ok' : 'bad'} />
          Readable
        </dt>
        <dd>{info.readable ? 'The container can list the folder.' : 'The container cannot read this folder.'}</dd>
      </div>
      <div className="check">
        <dt>
          <Mark tone={info.permissions_ok === false || info.state === 'read_only' ? 'bad' : info.state === 'ready' || info.permissions_ok ? 'ok' : 'warn'} />
          Writable
        </dt>
        <dd>{info.state === 'read_only' ? info.detail : info.state === 'ready' ? 'A test write and fsync succeeded just now.' : info.permissions_ok === false ? 'Grant this container write access to the archive share.' : info.readable ? 'Permissions checked. Setup confirms with a test write.' : 'Not checked yet.'}</dd>
      </div>
      <div className="check">
        <dt>
          <Mark tone={info.free_bytes === null ? 'warn' : 'ok'} />
          Free space
        </dt>
        <dd>
          {info.free_bytes === null ? 'Unknown.' : `${bytes(info.free_bytes)} free of ${bytes(info.total_bytes)}.`}
          {info.unraid_user_share ? ' This is an Unraid user share: free space is the total across disks, and each file must still fit on one disk.' : ''}
        </dd>
      </div>
      <div className="check">
        <dt>
          <Mark tone={info.network_fs ? 'warn' : 'ok'} />
          Filesystem
        </dt>
        <dd>
          {info.fs_type ?? 'unknown'}
          {info.network_fs ? ' (network share: works, but run only one LLM Ark against it).' : ''}
        </dd>
      </div>
      <div className="check">
        <dt>
          <Mark tone={existing ? 'ok' : 'warn'} />
          Archive identity
        </dt>
        <dd>
          {existing
            ? `Existing archive ${info.archive_id!.slice(0, 8)}${info.label ? ` (${info.label})` : ''}, created ${info.created_at ? date(Date.parse(info.created_at) / 1000) : 'earlier'}, ${info.existing_snapshots ?? 0} saved snapshots.`
            : 'No archive here yet.'}
        </dd>
      </div>
    </dl>
  );
}

interface InspectResult {
  archive_id: string;
  label: string | null;
  created_at: string | null;
  snapshots: { repo_id: string; commit: string; bytes: number; files: number; last_recorded_verification: string | null }[];
  errors: { path: string; error: string }[];
  total_bytes: number;
}

export function StorageSetup({ info, onChanged, reload }: { info: StorageInfo; onChanged: () => void; reload: () => void }) {
  useTitle('Set up your archive');
  const [label, setLabel] = useState('ModelArchive');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [inspecting, setInspecting] = useState(false);
  const [confirmAdopt, setConfirmAdopt] = useState(false);
  const existing = !!info.archive_id;
  const inspect = useAsync<InspectResult | null>((signal) => (inspecting ? api<InspectResult>('/api/storage/inspect', { signal }) : Promise.resolve(null)), [inspecting]);

  const enroll = async () => {
    setBusy(true);
    setError(null);
    try {
      await api('/api/storage/enroll', { method: 'POST', body: { label } });
      onChanged();
      reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const adopt = async () => {
    setBusy(true);
    setError(null);
    try {
      await api('/api/storage/adopt', { method: 'POST', body: { archive_id: info.archive_id } });
      onChanged();
      reload();
    } catch (e) {
      setError(e);
      setConfirmAdopt(false);
    } finally {
      setBusy(false);
    }
  };
  const recheck = async () => {
    await api('/api/storage/recheck', { method: 'POST' }).catch(() => undefined);
    reload();
  };

  return (
    <div className="page-pad narrow stack">
      <div className="stack-sm">
        <h1>{existing ? 'An archive is already here' : 'Set up your archive'}</h1>
        <p className="muted">
          {existing
            ? 'This folder holds an LLM Ark archive. Inspect it without changing anything, then adopt it to rebuild your library from its manifests.'
            : `LLM Ark stores every model under ${info.path}. Map a dedicated share there (on Unraid: /mnt/user/ModelArchive), then set it up below.`}
        </p>
      </div>
      <div className={`notice ${info.state === 'not_mounted' || info.state === 'unreadable' ? 'bad' : ''}`} role="status">
        <div className="notice-title">{info.headline}</div>
        <div className="notice-body">{info.detail}</div>
      </div>
      <StorageChecks info={info} />
      <ErrorNotice error={error} />
      {info.state === 'not_mounted' || info.state === 'unreadable' ? (
        <div className="row">
          <button className="btn" onClick={recheck}>
            Check again
          </button>
        </div>
      ) : existing ? (
        <div className="stack">
          <div className="row">
            <button className="btn" onClick={() => setInspecting(true)} disabled={inspecting}>
              Inspect read-only
            </button>
            <button className="btn primary" onClick={() => setConfirmAdopt(true)} disabled={busy}>
              Adopt this archive
            </button>
          </div>
          {inspect.data ? (
            <section className="card stack-sm" aria-label="Archive contents">
              <h2>
                {inspect.data.snapshots.length} snapshots · {bytes(inspect.data.total_bytes)}
              </h2>
              <table className="files">
                <thead>
                  <tr>
                    <th scope="col">Model</th>
                    <th scope="col">Revision</th>
                    <th scope="col" className="num">
                      Size
                    </th>
                    <th scope="col">Last recorded check</th>
                  </tr>
                </thead>
                <tbody>
                  {inspect.data.snapshots.map((s) => (
                    <tr key={s.repo_id + s.commit}>
                      <td className="fname">{s.repo_id}</td>
                      <td>
                        <code>{s.commit.slice(0, 7)}</code>
                      </td>
                      <td className="num">{bytes(s.bytes)}</td>
                      <td>{s.last_recorded_verification ? date(Date.parse(s.last_recorded_verification) / 1000) : 'none'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {inspect.data.errors.length ? (
                <p className="small" style={{ color: 'var(--bad)' }}>
                  {inspect.data.errors.length} folder(s) could not be read as snapshots and will be left alone.
                </p>
              ) : null}
            </section>
          ) : null}
        </div>
      ) : (
        <div className="card stack">
          <div>
            <label className="field-label" htmlFor="label">
              Archive name
            </label>
            <input id="label" type="text" value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} />
            <div className="hint">Shown in the app only. A random identity is also written into the folder so the app can tell this archive apart from any other.</div>
          </div>
          <div className="row">
            <button type="button" className="btn" onClick={recheck}>Check again</button>
            <button className="btn primary" onClick={enroll} disabled={busy || info.state !== 'not_enrolled' || info.can_enroll === false}>
              {busy ? 'Setting up…' : `Use ${info.path} as the archive`}
            </button>
          </div>
        </div>
      )}
      <Dialog open={confirmAdopt} title="Adopt this archive?" onClose={() => setConfirmAdopt(false)}>
        <p>
          LLM Ark will rebuild its library from the {info.existing_snapshots ?? 0} snapshot manifests in <code>{info.path}</code>. No model files are changed or
          moved. Afterwards, choose Verify all in the Library to confirm every file on this server.
        </p>
        <div className="dialog-actions">
          <button className="btn" onClick={() => setConfirmAdopt(false)}>
            Cancel
          </button>
          <button className="btn primary" onClick={adopt} disabled={busy}>
            {busy ? 'Adopting…' : 'Adopt archive'}
          </button>
        </div>
      </Dialog>
    </div>
  );
}

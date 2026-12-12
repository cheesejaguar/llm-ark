import { useState, type FormEvent } from 'react';
import { api, setCsrf } from '../api';
import { CopyButton, ErrorNotice, Notice, useAsync, useTitle, useToast } from '../components/ui';
import { applyTheme, storedTheme, type Theme } from '../theme';
import { bytes, dateTime } from '../format';
import { StorageChecks, type StorageInfo } from './StorageSetup';
import { Maintenance } from './Maintenance';

interface TokenInfo {
  configured: boolean;
  source: 'none' | 'saved' | 'secret-file';
  account: string | null;
  role: string | null;
  saved_at: number | null;
  warnings: string[];
}
interface AppSettings {
  version: string;
  upstream: { name: string; repo: string; commit: string; version: string };
  hub: string;
  export_dir: string | null;
  cookie_secure: boolean;
  demo: boolean;
  user: string;
  archive_dir: string;
  discover_enabled: boolean;
}

export function SettingsPage({ storage, onSignedOut }: { storage: StorageInfo | null; onSignedOut: () => void }) {
  useTitle('Settings');
  const settings = useAsync((signal) => api<AppSettings>('/api/settings', { signal }), []);
  const [latestBackup, setLatestBackup] = useState<string | null>(null);
  return (
    <div className="page-pad narrow">
      <h1>Settings</h1>
      {storage ? <StorageSection s={storage} latestBackup={latestBackup} onBackup={setLatestBackup} /> : null}
      {settings.data && !settings.data.demo ? <Maintenance /> : null}
      <TokenSection />
      {settings.data ? <DiscoverSection initial={settings.data.discover_enabled} /> : null}
      <AccountSection user={settings.data?.user} onSignedOut={onSignedOut} />
      <AppearanceSection />
      {settings.data ? <AboutSection a={settings.data} /> : null}
    </div>
  );
}

function StorageSection({ s, latestBackup, onBackup }: {
  s: StorageInfo;
  latestBackup: string | null;
  onBackup: (name: string) => void;
}) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const used = s.total_bytes && s.free_bytes !== null ? s.total_bytes - s.free_bytes : null;
  const backup = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ path: string }>('/api/storage/backup', { method: 'POST' });
      const name = r.path.split('/').pop() ?? r.path;
      onBackup(name);
      toast(`Catalog backup written to ${name}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="settings-section" aria-labelledby="storage-h">
      <h2 id="storage-h">Archive storage</h2>
      <dl className="idblock">
        <div>
          <dt>Share</dt>
          <dd>{s.path}</dd>
        </div>
        <div>
          <dt>Archive</dt>
          <dd>{s.archive_id ? `${s.label ?? 'Unnamed'} · ${s.archive_id.slice(0, 8)}` : 'Not set up'}</dd>
        </div>
        <div>
          <dt>Filesystem</dt>
          <dd>{s.fs_type ?? 'unknown'}</dd>
        </div>
        <div>
          <dt>Capacity</dt>
          <dd>
            {bytes(s.free_bytes)} free{s.total_bytes ? ` of ${bytes(s.total_bytes)}` : ''}
            {used !== null ? ` (${bytes(used)} used)` : ''}
          </dd>
        </div>
      </dl>
      {s.state !== 'ready' ? <Notice tone={s.state === 'read_only' ? 'warn' : 'bad'} title={s.headline}>{s.detail}</Notice> : null}
      <StorageChecks info={s} />
      {s.config_fs_warning ? <Notice tone="warn" title="Appdata location">{s.config_fs_warning}</Notice> : null}
      {s.orphan_staging && s.orphan_staging.length ? (
        <Notice tone="warn" title={`${s.orphan_staging.length} leftover staging folder(s)`}>
          Found under <code>.llm-ark/staging/</code> without a matching transfer. They are kept until you remove them by hand; LLM Ark does not prune automatically.
        </Notice>
      ) : null}
      <div className="stack-sm">
        <h3>Catalog backups</h3>
        <p className="small muted">
          LLM Ark keeps the last seven catalog backups in <code>.llm-ark/catalog-backups/</code> on the archive share.
          New backups exclude sign-in data. Create an admin account after restoring one.
        </p>
        {latestBackup ? (
          <p className="small">Latest backup · {latestBackup}</p>
        ) : s.catalog_backups && s.catalog_backups.length ? (
          <p className="small">
            Latest: {s.catalog_backups[s.catalog_backups.length - 1].name} · {dateTime(s.catalog_backups[s.catalog_backups.length - 1].at)}
          </p>
        ) : null}
        <ErrorNotice error={error} />
        <div>
          <button className="btn" onClick={backup} disabled={busy || !s.can_write || !!s.demo}>
            {busy ? 'Writing…' : 'Back up catalog now'}
          </button>
        </div>
      </div>
      <div className="stack-sm">
        <h3>Restoring on another machine</h3>
        <p className="small">
          Copy the whole archive share, hidden files included (<code>rsync -a</code>), start LLM Ark there with empty appdata, choose Inspect read-only, then
          Adopt this archive, then Verify all. No internet is needed. Every snapshot also carries its own <code>llm-ark.json</code> manifest, so files can be
          checked without LLM Ark. This copy is preserved, not backed up: keep a second, independent copy elsewhere.
        </p>
      </div>
      {s.export ? (
        <div className="stack-sm">
          <h3>Export folder</h3>
          <p className="small">
            {s.export.available ? `Verified exports are copied to ${s.export.path}.` : `${s.export.path} is configured but not available.`}
          </p>
        </div>
      ) : null}
    </section>
  );
}

function TokenSection() {
  const toast = useToast();
  const [tick, setTick] = useState(0);
  const info = useAsync((signal) => api<TokenInfo>('/api/token', { signal }), [tick]);
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const t = info.data;
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api('/api/token', { method: 'PUT', body: { token: value } });
      setValue('');
      toast('Token saved');
      setTick((n) => n + 1);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await api('/api/token', { method: 'DELETE' });
      toast('Token removed');
      setTick((n) => n + 1);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="settings-section" id="token" aria-labelledby="token-h">
      <h2 id="token-h">Hugging Face access</h2>
      <p className="small">
        Public models need nothing here. For a private or gated model, first open it on Hugging Face and request access with your account. Once access is granted,
        create a <b>read-only</b> or <b>fine-grained read</b> token under Hugging Face → Settings → Access Tokens and paste it below. LLM Ark rejects tokens that can
        write.
      </p>
      {t ? (
        t.configured ? (
          <Notice tone="ok" title={t.source === 'secret-file' ? 'Token provided by a read-only secret file.' : 'A token is saved.'}>
            {t.account ? `Account: ${t.account}` : ''}
            {t.role ? ` · access: ${t.role === 'fineGrained' ? 'fine-grained' : t.role}` : ''}
            {t.saved_at ? ` · saved ${dateTime(t.saved_at)}` : ''}. The token itself is never shown again.
            {t.warnings.map((w) => (
              <p key={w}>{w}</p>
            ))}
          </Notice>
        ) : (
          <p className="small muted">No token saved. Only public models can be archived.</p>
        )
      ) : null}
      <ErrorNotice error={error} />
      {t?.source !== 'secret-file' ? (
        <form className="stack-sm" onSubmit={save}>
          <label className="field-label" htmlFor="hf-token">
            {t?.configured ? 'Replace token' : 'Read-only token'}
          </label>
          <input id="hf-token" type="password" autoComplete="off" spellCheck={false} placeholder="hf_…" value={value} onChange={(e) => setValue(e.target.value)} />
          <div className="row">
            <button className="btn primary" type="submit" disabled={busy || value.length < 10}>
              {busy ? 'Checking…' : 'Check and save'}
            </button>
            {t?.configured ? (
              <button className="btn danger" type="button" onClick={remove} disabled={busy}>
                Remove token
              </button>
            ) : null}
          </div>
          <p className="hint">The token is checked with Hugging Face, stored in appdata with owner-only permissions, and never returned to the browser.</p>
        </form>
      ) : null}
    </section>
  );
}

function DiscoverSection({ initial }: { initial: boolean }) {
  const [on, setOn] = useState(initial);
  const toast = useToast();
  return (
    <section className="settings-section" aria-labelledby="discover-h">
      <h2 id="discover-h">Discover</h2>
      <p className="small">
        When you open Discover, LLM Ark fetches Hugging Face’s public trending and popular lists anonymously (no token, nothing about your archive is sent) and
        keeps them for six hours. It never polls in the background.
      </p>
      <label className="row small">
        <input
          type="checkbox"
          checked={on}
          onChange={async (e) => {
            const next = e.target.checked;
            await api('/api/settings/discover', { method: 'PUT', body: { enabled: next } });
            setOn(next);
            toast(next ? 'Discover is on' : 'Discover is off; no listing requests will be made');
          }}
        />
        Use Discover
      </label>
    </section>
  );
}

function AccountSection({ user, onSignedOut }: { user?: string; onSignedOut: () => void }) {
  const toast = useToast();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const change = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ csrf_token: string }>('/api/auth/password', { method: 'POST', body: { current, new: next } });
      setCsrf(r.csrf_token);
      setCurrent('');
      setNext('');
      toast('Password changed. Other sessions were signed out.');
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="settings-section" aria-labelledby="account-h">
      <h2 id="account-h">Account</h2>
      <p className="small">Signed in as {user ?? '…'}.</p>
      <form className="stack-sm" onSubmit={change}>
        <div>
          <label className="field-label" htmlFor="pw-current">
            Current password
          </label>
          <input id="pw-current" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </div>
        <div>
          <label className="field-label" htmlFor="pw-new">
            New password
          </label>
          <input id="pw-new" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} aria-describedby="pw-new-hint" />
          <div className="hint" id="pw-new-hint">
            At least 12 characters.
          </div>
        </div>
        <ErrorNotice error={error} />
        <div className="row">
          <button className="btn" type="submit" disabled={busy || !current || next.length < 12}>
            Change password
          </button>
        </div>
      </form>
      <div className="row">
        <button
          className="btn"
          onClick={async () => {
            const r = await api<{ ended: number }>('/api/auth/logout-others', { method: 'POST' });
            toast(`Signed out ${r.ended} other session(s)`);
          }}
        >
          Sign out other devices
        </button>
        <button
          className="btn"
          onClick={async () => {
            await api('/api/auth/logout', { method: 'POST' }).catch(() => undefined);
            setCsrf(null);
            onSignedOut();
          }}
        >
          Sign out
        </button>
      </div>
    </section>
  );
}

function AppearanceSection() {
  const [theme, setTheme] = useState<Theme>(storedTheme());
  return (
    <section className="settings-section" aria-labelledby="appearance-h">
      <h2 id="appearance-h">Appearance</h2>
      <fieldset className="row" style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="field-label">Theme</legend>
        {(['system', 'light', 'dark'] as Theme[]).map((t) => (
          <label key={t} className="row small" style={{ marginRight: 12 }}>
            <input
              type="radio"
              name="theme"
              value={t}
              checked={theme === t}
              onChange={() => {
                setTheme(t);
                applyTheme(t);
              }}
            />
            {t === 'system' ? 'Match system' : t === 'light' ? 'Light' : 'Dark'}
          </label>
        ))}
      </fieldset>
    </section>
  );
}

function AboutSection({ a }: { a: AppSettings }) {
  return (
    <section className="settings-section" aria-labelledby="about-h">
      <h2 id="about-h">About</h2>
      <dl className="facts">
        <dt>LLM Ark</dt>
        <dd>Version {a.version} · MIT license (applies to this app, not to archived models)</dd>
        <dt>Download engine</dt>
        <dd>
          {a.upstream.name} {a.upstream.version}, pinned at <code>{a.upstream.commit.slice(0, 12)}</code> <CopyButton value={a.upstream.commit} label="Copy commit" />
          <div className="xs muted">
            Forked from <a href={a.upstream.repo} target="_blank" rel="noopener noreferrer">{a.upstream.repo.replace('https://', '')}</a> (MIT, © xlr8harder). LLM Ark
            is an independent project, not affiliated with Hugging Face or the upstream author.
          </div>
        </dd>
        <dt>Hub</dt>
        <dd>{a.hub} only; no other hosts are contacted except Hugging Face’s own download CDNs.</dd>
        <dt>Telemetry</dt>
        <dd>None. No accounts, analytics or update checks.</dd>
      </dl>
    </section>
  );
}

import { useCallback, useEffect, useState } from 'react';
import { Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { api, setAuthLostHandler, setCsrf, type LibraryResponse } from './api';
import { ArkMark, DiscoverIcon, LibraryIcon, SettingsIcon, TransfersIcon } from './components/icons';
import { Discover } from './pages/Discover';
import { useAsync } from './components/ui';
import { bytes } from './format';
import { LiveProvider, useLive } from './live';
import { AddModel } from './pages/AddModel';
import { Inspector } from './pages/Inspector';
import { Library } from './pages/Library';
import { Login, SetupAdmin } from './pages/Auth';
import { SettingsPage } from './pages/Settings';
import { StorageSetup, type StorageInfo } from './pages/StorageSetup';
import { TransferDetail, Transfers } from './pages/Transfers';

interface Boot {
  version: string;
  demo: boolean;
  admin_exists: boolean;
  authenticated: boolean;
  user: string | null;
  csrf_token: string | null;
  setup_code_file: boolean;
}

export function App() {
  const [boot, setBoot] = useState<Boot | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Boot>('/api/bootstrap')
      .then((b) => {
        setCsrf(b.csrf_token);
        setBoot(b);
        setBootError(null);
      })
      .catch((e) => setBootError(e.message));
  }, []);

  useEffect(() => {
    load();
    setAuthLostHandler(() => setBoot((b) => (b ? { ...b, authenticated: false, csrf_token: null } : b)));
  }, [load]);

  if (bootError) {
    return (
      <main className="auth-wrap">
        <div className="auth-card">
          <div className="brand">
            <ArkMark /> <span>LLM Ark</span>
          </div>
          <div className="notice bad" role="alert">
            <div className="notice-title">{bootError}</div>
            <div className="row">
              <button className="btn" onClick={load}>
                Try again
              </button>
            </div>
          </div>
        </div>
      </main>
    );
  }
  if (!boot) return <main className="auth-wrap" aria-busy="true" />;
  if (!boot.admin_exists) return <SetupAdmin hasFileCode={boot.setup_code_file} onDone={load} />;
  if (!boot.authenticated) return <Login onDone={load} />;
  return (
    <LiveProvider enabled>
      <Shell demo={boot.demo} onSignedOut={load} />
    </LiveProvider>
  );
}

function Shell({ demo, onSignedOut }: { demo: boolean; onSignedOut: () => void }) {
  const live = useLive();
  const location = useLocation();
  const storage = useAsync((signal) => api<StorageInfo>('/api/storage', { signal }), [live.storageTick]);
  const library = useAsync((signal) => api<LibraryResponse>('/api/library', { signal }), [live.libraryTick]);
  const [recheckBusy, setRecheckBusy] = useState(false);
  const s = storage.data;
  const needsSetup = s && !s.expected_id && s.state !== 'ready';
  const activeTransfers = library.data?.totals.active_jobs ?? 0;
  const problem = s && s.expected_id && s.state !== 'ready' ? s : null;

  const recheck = async () => {
    setRecheckBusy(true);
    try {
      const fresh = await api<StorageInfo>('/api/storage/recheck', { method: 'POST' });
      storage.setData({ ...(storage.data as StorageInfo), ...fresh });
    } finally {
      setRecheckBusy(false);
    }
  };

  return (
    <div className="shell">
      <a className="skip-link" href="#content">
        Skip to content
      </a>
      <aside className="rail" aria-label="LLM Ark">
        <NavLink to="/library" className="brand" aria-label="LLM Ark, Library">
          <ArkMark /> <span>LLM Ark</span>
        </NavLink>
        <nav className="nav" aria-label="Primary">
          <NavLink to="/library">
            <LibraryIcon /> <span className="label">Library</span>
            {library.data ? <span className="count">{library.data.totals.models}</span> : null}
          </NavLink>
          <NavLink to="/discover">
            <DiscoverIcon /> <span className="label">Discover</span>
          </NavLink>
          <NavLink to="/transfers">
            <TransfersIcon /> <span className="label">Transfers</span>
            {activeTransfers ? <span className="count">{activeTransfers} active</span> : null}
          </NavLink>
          <NavLink to="/settings">
            <SettingsIcon /> <span className="label">Settings</span>
          </NavLink>
        </nav>
        {s ? (
          <div className="capacity" aria-label="Archive capacity">
            <div>
              <strong>{s.label || 'Archive'}</strong> ·{' '}
              {s.state === 'ready' ? 'ready' : s.state === 'read_only' ? 'read-only' : ['not_mounted', 'marker_missing', 'wrong_archive', 'unreadable'].includes(s.state) ? 'offline' : s.state.replace(/_/g, ' ')}
            </div>
            {s.total_bytes ? (
              <div className="meter" aria-hidden="true">
                <i style={{ width: `${Math.min(100, (100 * (s.total_bytes - (s.free_bytes ?? 0))) / s.total_bytes)}%` }} />
              </div>
            ) : null}
            {s.free_bytes !== null ? (
              <div>
                <strong>{bytes(s.free_bytes)}</strong> free{s.total_bytes ? ` of ${bytes(s.total_bytes)}` : ''}
              </div>
            ) : null}
          </div>
        ) : null}
      </aside>
      <div className="main">
        {demo ? (
          <div className="banner demo" role="note">
            <b>Demo data.</b> <span>Nothing shown here exists on disk, and actions are disabled.</span>
          </div>
        ) : null}
        {problem ? (
          <div className={`banner ${['not_mounted', 'marker_missing', 'wrong_archive', 'unreadable'].includes(problem.state) ? 'bad' : ''}`} role="alert">
            <b>{problem.headline}</b>
            <span>{problem.detail}</span>
            <button className="btn small" onClick={recheck} disabled={recheckBusy}>
              {recheckBusy ? 'Checking…' : 'Check again'}
            </button>
          </div>
        ) : null}
        {live.mode === 'polling' ? (
          <div className="banner" role="status">
            <span>Live updates paused; refreshing every few seconds.</span>
          </div>
        ) : null}
        <main id="content" tabIndex={-1} className="main" style={{ flex: 1, minHeight: 0 }}>
          {needsSetup && !location.pathname.startsWith('/settings') ? (
            <StorageSetup info={s!} onChanged={() => storage.setData(null)} reload={() => window.location.reload()} />
          ) : (
            <Routes>
              <Route path="/" element={<Navigate to="/library" replace />} />
              <Route path="/library" element={<Library data={library.data} error={library.error} loading={library.loading} />}>
                <Route path=":owner/:name" element={<Inspector key={location.pathname} canExport={!!storage.data?.export?.available} />} />
              </Route>
              <Route path="/add" element={<AddModel key={location.search} storage={s} />} />
              <Route path="/discover" element={<Discover />} />
              <Route path="/transfers" element={<Transfers />} />
              <Route path="/transfers/:id" element={<TransferDetail key={location.pathname} />} />
              <Route path="/settings" element={<SettingsPage storage={s} onSignedOut={onSignedOut} />} />
              <Route path="*" element={<Navigate to="/library" replace />} />
            </Routes>
          )}
        </main>
        <nav className="tabbar" aria-label="Primary">
          <NavLink to="/library">
            <LibraryIcon />
            Library
          </NavLink>
          <NavLink to="/discover">
            <DiscoverIcon />
            Discover
          </NavLink>
          <NavLink to="/transfers">
            <TransfersIcon />
            {activeTransfers ? `Transfers (${activeTransfers})` : 'Transfers'}
          </NavLink>
          <NavLink to="/settings">
            <SettingsIcon />
            Settings
          </NavLink>
        </nav>
      </div>
    </div>
  );
}

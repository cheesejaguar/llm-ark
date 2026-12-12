import { useDeferredValue, useEffect, useMemo, useState, type KeyboardEvent, type MouseEvent } from 'react';
import { Link, Outlet, useMatch, useNavigate, useSearchParams } from 'react-router-dom';
import { api, type LibraryResponse, type ModelSummary } from '../api';
import { PlusIcon, SearchIcon, SortIcon } from '../components/icons';
import { StatusLabel } from '../components/Status';
import { Dialog, ErrorNotice, useTitle, useToast } from '../components/ui';
import { ago, bytes, duration, plural } from '../format';
import { GroupedTable } from './LibraryGroups';
import { useLive } from '../live';

type SortKey = 'name' | 'size' | 'verified' | 'added' | 'revisions' | 'status';

const STATUS_FILTERS: { value: string; label: string; test: (m: ModelSummary) => boolean }[] = [
  { value: 'all', label: 'All statuses', test: () => true },
  { value: 'attention', label: 'Needs attention', test: (m) => ['missing', 'damaged', 'failed', 'unverified'].includes(m.status) },
  { value: 'intact', label: 'Intact', test: (m) => m.status === 'intact' || m.status === 'intact_upstream_gone' },
  { value: 'active', label: 'In progress', test: (m) => ['downloading', 'queued', 'verifying', 'repairing', 'exporting'].includes(m.status) },
  { value: 'unverified', label: 'Not verified here', test: (m) => m.status === 'unverified' },
  { value: 'gone', label: 'Gone from Hugging Face', test: (m) => m.upstream_state === 'gone' },
];

const STALE_SECONDS = 90 * 86400;
const stale = (m: ModelSummary) => !!m.last_verified_at && Date.now() / 1000 - m.last_verified_at > STALE_SECONDS;
const ageText = (m: ModelSummary) =>
  m.last_verified_at ? `${stale(m) ? 'last checked' : 'checked'} ${ago(m.last_verified_at)}` : 'not verified here';

const STATUS_ORDER: Record<string, number> = {
  damaged: 0, missing: 1, failed: 2, unverified: 3, downloading: 4, verifying: 4, repairing: 4, queued: 5, canceled: 6, intact_upstream_gone: 7, intact: 8, empty: 9,
};

export function Library({ data, error, loading }: { data: LibraryResponse | null; error: unknown; loading: boolean }) {
  useTitle('Library');
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const live = useLive();
  const inspectorMatch = useMatch('/library/:owner/:name');
  const selected = inspectorMatch ? `${inspectorMatch.params.owner}/${inspectorMatch.params.name}` : null;
  const q = params.get('q') ?? '';
  const deferredQ = useDeferredValue(q);
  const status = params.get('status') ?? 'all';
  const tag = params.get('tag') ?? '';
  const view = params.get('view') === 'list' ? 'list' : 'labs';
  const sort = (params.get('sort') as SortKey) ?? 'name';
  const dir = (params.get('dir') as 'asc' | 'desc') ?? (sort === 'name' ? 'asc' : 'desc');

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value === null || value === '' || (key === 'status' && value === 'all')) next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  };
  const clearFilters = () => setParams(view === 'list' ? new URLSearchParams({ view: 'list' }) : new URLSearchParams(), { replace: true });
  const setSort = (key: SortKey) => {
    const next = new URLSearchParams(params);
    const nextDir = sort === key ? (dir === 'asc' ? 'desc' : 'asc') : key === 'name' ? 'asc' : 'desc';
    next.set('sort', key);
    next.set('dir', nextDir);
    setParams(next, { replace: true });
  };

  const filteredModels = useMemo(() => {
    const list = data?.models ?? [];
    const needle = deferredQ.trim().toLowerCase();
    const filter = STATUS_FILTERS.find((f) => f.value === status) ?? STATUS_FILTERS[0];
    const haystack = (m: ModelSummary) =>
      [m.repo_id, m.license ?? '', m.taxonomy.lab_name, m.taxonomy.family, m.taxonomy.version, m.taxonomy.quant_kind, ...m.taxonomy.quant_levels]
        .join(' ')
        .toLowerCase();
    const filtered = list.filter((m) => (!needle || haystack(m).includes(needle)) && filter.test(m) && (!tag || m.tags.includes(tag)));
    const mul = dir === 'asc' ? 1 : -1;
    const key = (m: ModelSummary): number | string => {
      switch (sort) {
        case 'size':
          return m.bytes;
        case 'verified':
          return m.last_verified_at ?? 0;
        case 'added':
          return m.added_at;
        case 'revisions':
          return m.revisions;
        case 'status':
          return STATUS_ORDER[m.status] ?? 99;
        default:
          return `${m.name.toLowerCase()}\u0000${m.owner.toLowerCase()}`;
      }
    };
    return filtered.sort((a, b) => {
      const ka = key(a);
      const kb = key(b);
      if (ka < kb) return -1 * mul;
      if (ka > kb) return 1 * mul;
      return a.name.localeCompare(b.name) || a.owner.localeCompare(b.owner);
    });
  }, [data, deferredQ, status, tag, sort, dir]);

  const models = useMemo(() => filteredModels.map((m) => {
    const p = m.progress?.job_id ? live.progress[m.progress.job_id] : undefined;
    return p ? { ...m, progress: { ...m.progress, bytes_done: p.bytes_done, bytes_total: p.bytes_total ?? m.progress?.bytes_total, phase: p.phase ?? m.progress?.phase } } : m;
  }), [filteredModels, live.progress]);

  const tags = useMemo(() => Array.from(new Set((data?.models ?? []).flatMap((m) => m.tags))).sort(), [data]);
  const filtering = !!q || status !== 'all' || !!tag;
  const search = params.toString() ? `?${params.toString()}` : '';
  const open = (m: ModelSummary) => navigate(`/library/${m.repo_id}${search}`);
  const rowClick = (e: MouseEvent<HTMLTableRowElement>, m: ModelSummary) => {
    if ((e.target as HTMLElement).closest('a,button')) return;
    open(m);
  };
  const rowKey = (e: KeyboardEvent<HTMLTableRowElement>, m: ModelSummary) => {
    if (e.key === 'Enter' && e.target === e.currentTarget) open(m);
  };
  const sortHeader = (key: SortKey, label: string, className = '') => (
    <th scope="col" className={className} aria-sort={sort === key ? (dir === 'asc' ? 'ascending' : 'descending') : undefined}>
      <button type="button" onClick={() => setSort(key)}>
        {label}
        <SortIcon dir={sort === key ? dir : null} />
      </button>
    </th>
  );
  const failures = data?.recent_failures ?? [];
  const offline = !!data && !['ready', 'read_only', 'busy'].includes(data.storage.state);
  const toast = useToast();
  const [verifyAsk, setVerifyAsk] = useState(false);
  const [verifyBusy, setVerifyBusy] = useState(false);
  const verifiable = models.filter((m) => m.revisions > 0);
  const verifyBytes = verifiable.reduce((n, m) => n + m.bytes, 0);
  const verifyAll = async () => {
    setVerifyBusy(true);
    try {
      const r = await api<{ queued: number; already_queued: number }>('/api/verify-many', { method: 'POST', body: { repo_ids: verifiable.map((m) => m.repo_id) } });
      toast(`Queued ${plural(r.queued, 'verification')}${r.already_queued ? ` (${r.already_queued} already queued)` : ''}. They run one at a time in Transfers.`);
      setVerifyAsk(false);
    } catch (e) {
      toast((e as Error).message);
    } finally {
      setVerifyBusy(false);
    }
  };
  const isEmpty = !!data && data.models.length === 0;
  // When the inspector covers the list (tablet and phone), take everything behind it out of the
  // tab order and the accessibility tree so focus can never land on a hidden control.
  useEffect(() => {
    if (!selected) return;
    const mq = window.matchMedia('(max-width: 1099px)');
    const apply = () => {
      const behind = document.querySelectorAll<HTMLElement>('.library-list, .tabbar, .rail, .banner, .skip-link');
      behind.forEach((el) => {
        if (mq.matches) el.setAttribute('inert', '');
        else el.removeAttribute('inert');
      });
    };
    apply();
    mq.addEventListener('change', apply);
    return () => {
      mq.removeEventListener('change', apply);
      document.querySelectorAll<HTMLElement>('[inert]').forEach((el) => el.removeAttribute('inert'));
    };
  }, [selected]);

  return (
    <div className={`library ${selected ? 'with-inspector' : ''}`}>
      <section className="library-list" aria-label="Library">
        <div className="library-head">
          <div className="page-head">
            <h1>Library</h1>
            {data && !isEmpty ? (
              <span className="sum">
                {plural(data.totals.models, 'model')} · {bytes(data.totals.bytes)}
                {data.totals.attention ? (
                  <>
                    {' · '}
                    <button className="linkish" onClick={() => setParam('status', 'attention')}>
                      {data.totals.attention} need{data.totals.attention === 1 ? 's' : ''} attention
                    </button>
                  </>
                ) : null}
              </span>
            ) : null}
          </div>
          {failures.length ? (
            <ul className="trouble" aria-label="Recent failures">
              {failures.slice(0, 3).map((f) => (
                <li key={f.job_id}>
                  <b>{f.repo_id}</b>: {f.message?.split('. ')[0].replace(/\.$/, '')}. <Link to={`/transfers/${f.job_id}`}>Open transfer</Link>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
        {isEmpty ? null : (
        <div className="toolbar" role="search">
          <div className="search">
            <SearchIcon />
            <label className="visually-hidden" htmlFor="lib-search">
              Search models
            </label>
            <input id="lib-search" type="search" placeholder="Search models" value={q} onChange={(e) => setParam('q', e.target.value)} />
          </div>
          <label className="visually-hidden" htmlFor="lib-status">
            Status
          </label>
          <select id="lib-status" value={status} onChange={(e) => setParam('status', e.target.value)}>
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
          <label className="visually-hidden" htmlFor="lib-tag">
            Tag
          </label>
          <select id="lib-tag" value={tag} onChange={(e) => setParam('tag', e.target.value)} disabled={!tags.length}>
            <option value="">All tags</option>
            {tags.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
          {view === 'list' ? (
          <>
          <label className="visually-hidden sort-select" htmlFor="lib-sort">
            Sort by
          </label>
          <select id="lib-sort" className="sort-select" value={`${sort}:${dir}`} onChange={(e) => {
            const [s, d] = e.target.value.split(':');
            const next = new URLSearchParams(params);
            next.set('sort', s);
            next.set('dir', d);
            setParams(next, { replace: true });
          }}>
            <option value="name:asc">Name, A to Z</option>
            <option value="size:desc">Size, largest first</option>
            <option value="size:asc">Size, smallest first</option>
            <option value="verified:desc">Verified, newest first</option>
            <option value="verified:asc">Verified, oldest first</option>
            <option value="added:desc">Added, newest first</option>
            <option value="status:asc">Status, trouble first</option>
          </select>
          </>
          ) : null}
          <div className="segmented" role="group" aria-label="Arrange">
            <button type="button" aria-pressed={view === 'labs'} onClick={() => setParam('view', null)}>
              By lab
            </button>
            <button type="button" aria-pressed={view === 'list'} onClick={() => setParam('view', 'list')}>
              List
            </button>
          </div>
          <Link className="btn primary add" to="/add">
            <PlusIcon /> Add model
          </Link>
        </div>
        )}
        {data && !isEmpty ? (
          <div className="filter-summary">
            <span role="status">
              {filtering ? `Showing ${models.length} of ${data.models.length}.` : `${plural(data.models.length, 'model')}.`}
            </span>
            {filtering ? (
              <button className="linkish" onClick={() => clearFilters()}>
                Clear filters
              </button>
            ) : null}
            {verifiable.length ? (
              <button className="linkish" onClick={() => setVerifyAsk(true)} disabled={offline}>
                {filtering ? `Verify these ${verifiable.length}` : 'Verify all'}
              </button>
            ) : null}
          </div>
        ) : null}
        <Dialog open={verifyAsk} title={`Verify ${plural(verifiable.length, 'model')} offline?`} onClose={() => setVerifyAsk(false)}>
          <p>
            Every saved revision of these models is read back from disk and rehashed, one at a time: {bytes(verifyBytes)} in all, roughly{' '}
            {duration(verifyBytes / 150_000_000) ?? 'a few minutes'} on a single hard disk. Nothing is downloaded or changed. You can keep using LLM Ark meanwhile.
          </p>
          <div className="dialog-actions">
            <button className="btn" onClick={() => setVerifyAsk(false)}>
              Not now
            </button>
            <button className="btn primary" onClick={verifyAll} disabled={verifyBusy}>
              {verifyBusy ? 'Queuing…' : `Verify ${bytes(verifyBytes)}`}
            </button>
          </div>
        </Dialog>
        <div className="table-scroll">
          {error ? (
            <div className="page-pad">
              <ErrorNotice error={error} />
            </div>
          ) : !data && loading ? (
            <p className="page-pad muted" aria-busy="true">
              Loading the library…
            </p>
          ) : data && data.models.length === 0 ? (
            <div className="empty">
              <h2>No models yet</h2>
              <p className="muted">
                Add a Hugging Face model by its ID or page URL. LLM Ark pins the exact commit, downloads every file, verifies each byte and keeps the copy here
                even if the original changes or disappears.
              </p>
              <div className="row">
                <Link className="btn primary" to="/add">
                  <PlusIcon /> Add model
                </Link>
                <Link className="btn" to="/add?source=local">Import local files</Link>
                <Link className="btn quiet" to={`/add?repo=${encodeURIComponent('trl-internal-testing/tiny-Qwen2ForCausalLM-2.5')}`}>
                  Try a 21 MB test model first
                </Link>
              </div>
            </div>
          ) : models.length === 0 ? (
            <div className="empty">
              <h2>No models match</h2>
              <p className="muted">Nothing in the library matches these filters.</p>
              <div>
                <button className="btn" onClick={() => clearFilters()}>
                  Clear filters
                </button>
              </div>
            </div>
          ) : view === 'labs' ? (
            <GroupedTable models={models} selected={selected} search={search} offline={offline} onOpen={open} ageText={ageText} stale={stale} />
          ) : (
            <table className="models">
              <caption className="visually-hidden">Saved models. Select a model to open its details.</caption>
              <thead>
                <tr>
                  {sortHeader('name', 'Model', 'col-model')}
                  {sortHeader('revisions', 'Revisions', 'num col-revs')}
                  {sortHeader('size', 'Size', 'num col-size')}
                  {sortHeader('status', 'Status', 'col-status')}
                  {sortHeader('verified', 'Last verified', 'col-verified')}
                </tr>
              </thead>
              <tbody>
                {models.map((m) => {
                  const isSel = selected === m.repo_id;
                  return (
                    <tr key={m.repo_id} className={isSel ? 'selected' : undefined} onClick={(e) => rowClick(e, m)} onKeyDown={(e) => rowKey(e, m)}>
                      <td className="col-model">
                        <Link className="model-link" to={`/library/${m.repo_id}${search}`} aria-current={isSel ? 'true' : undefined} data-repo={m.repo_id}>
                          {m.name}
                        </Link>
                        <div className="owner">{m.local_only ? 'Local import' : m.owner}</div>
                      </td>
                      <td className="num col-revs">{m.revisions || '—'}</td>
                      <td className="num col-size">{m.bytes ? bytes(m.bytes) : '—'}</td>
                      <td className="col-status">
                        <StatusLabel model={m} showBar offline={offline} />
                        {m.revisions && m.last_verified_at && m.status !== 'downloading' ? (
                          <span className={`status-age ${stale(m) ? 'stale' : ''}`}>{ageText(m)}</span>
                        ) : null}
                      </td>
                      <td className={`col-verified ${stale(m) ? 'stale' : ''}`}>{m.revisions ? ageText(m) : '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </section>
      <Outlet />
    </div>
  );
}

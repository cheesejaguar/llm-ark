// Discover: Hugging Face's trending and popular models, organised like channels, ranked for this archive.
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, type DiscoverItem, type DiscoverResponse, type Lab } from '../api';
import { ErrorNotice, Notice, useAsync, useTitle, useToast } from '../components/ui';
import { ago, bytes, plural } from '../format';
import { useLive } from '../live';

const BASE_CHANNELS = [
  { id: 'for-you', label: 'For you', about: 'Ranked from what is trending and popular, the labs you follow and the families you already keep. Each pick says why.' },
  { id: 'trending', label: 'Trending', about: 'Hugging Face’s trending score for text and vision-language models.' },
  { id: 'popular', label: 'Most downloaded', about: 'Downloads on Hugging Face over the last 30 days.' },
  { id: 'quantizations', label: 'New builds of your models', about: 'Quantized uploads (GGUF, AWQ, MLX, …) of releases you keep, newest first.' },
];

function compact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(n >= 10_000 ? 0 : 1)}k`;
  return String(n);
}

function params(n: number | null): string | null {
  if (!n) return null;
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)}B params`;
  return `${Math.round(n / 1e6)}M params`;
}

export function Discover() {
  useTitle('Discover');
  const [search, setSearch] = useSearchParams();
  const channel = search.get('channel') || 'for-you';
  const live = useLive();
  const toast = useToast();
  const [tick, setTick] = useState(0);
  const labs = useAsync((signal) => api<{ labs: Lab[] }>('/api/discover/labs', { signal }), [tick]);
  const feed = useAsync<DiscoverResponse | null>(
    (signal) => (channel === 'labs' ? Promise.resolve(null) : api<DiscoverResponse>(`/api/discover?channel=${encodeURIComponent(channel)}`, { signal })),
    [channel, tick, live.discoverTick],
  );
  // While a background refresh runs, poll gently in case the live stream is unavailable.
  useEffect(() => {
    if (!feed.data?.refreshing) return;
    const t = window.setTimeout(() => setTick((n) => n + 1), 2500);
    return () => window.clearTimeout(t);
  }, [feed.data]);
  const followed = (labs.data?.labs ?? []).filter((l) => l.followed);
  const labOwner = channel.startsWith('lab:') ? channel.slice(4) : null;
  const lab = labOwner ? labs.data?.labs.find((l) => l.owner === labOwner) : undefined;
  const meta = BASE_CHANNELS.find((c) => c.id === channel);
  const title = meta?.label ?? (channel === 'labs' ? 'All labs' : lab?.name ?? labOwner ?? 'Discover');
  const go = (id: string) => setSearch(id === 'for-you' ? {} : { channel: id });

  const follow = async (owner: string, on: boolean) => {
    await api(`/api/labs/${encodeURIComponent(owner)}/follow`, { method: on ? 'PUT' : 'DELETE' });
    toast(on ? 'Following. Their new models will show up in For you.' : 'Unfollowed');
    setTick((n) => n + 1);
  };
  const refresh = async () => {
    try {
      await api('/api/discover/refresh', { method: 'POST', body: { channel } });
    } catch (e) {
      toast((e as Error).message);
    }
    setTick((n) => n + 1);
  };
  const dismiss = async (item: DiscoverItem) => {
    await api('/api/discover/dismiss', { method: 'POST', body: { repo_id: item.repo_id } });
    feed.setData(feed.data ? { ...feed.data, items: feed.data.items.filter((i) => i.repo_id !== item.repo_id) } : null);
    toast(`Hidden ${item.repo_id}`);
  };

  return (
    <div className="discover">
      <nav className="channels" aria-label="Discover channels">
        <ul>
          {BASE_CHANNELS.map((c) => (
            <li key={c.id}>
              <button type="button" aria-current={channel === c.id ? 'page' : undefined} onClick={() => go(c.id)}>
                {c.label}
              </button>
            </li>
          ))}
        </ul>
        <h2 className="channels-h">Labs you follow</h2>
        <ul>
          {followed.length ? (
            followed.map((l) => (
              <li key={l.owner}>
                <button type="button" aria-current={channel === `lab:${l.owner}` ? 'page' : undefined} onClick={() => go(`lab:${l.owner}`)}>
                  {l.name}
                </button>
              </li>
            ))
          ) : (
            <li className="xs muted channels-empty">None yet.</li>
          )}
          <li>
            <button type="button" aria-current={channel === 'labs' ? 'page' : undefined} onClick={() => go('labs')}>
              All labs…
            </button>
          </li>
        </ul>
      </nav>
      <div className="channel-picker">
        <label className="visually-hidden" htmlFor="channel-select">
          Channel
        </label>
        <select id="channel-select" value={channel} onChange={(e) => go(e.target.value)}>
          {BASE_CHANNELS.map((c) => (
            <option key={c.id} value={c.id}>
              {c.label}
            </option>
          ))}
          {followed.map((l) => (
            <option key={l.owner} value={`lab:${l.owner}`}>
              {l.name}
            </option>
          ))}
          {labOwner && !followed.some((l) => l.owner === labOwner) ? <option value={channel}>{title}</option> : null}
          <option value="labs">All labs…</option>
        </select>
      </div>
      <section className="feed" aria-labelledby="feed-title">
        <div className="feed-head">
          <div>
            <h1 id="feed-title">{title}</h1>
            <p className="small muted">
              {meta?.about ??
                (channel === 'labs'
                  ? 'Publishers on Hugging Face. Follow a lab to see its new models in For you.'
                  : `The newest and most downloaded models from ${title}.`)}
            </p>
          </div>
          {labOwner ? (
            <button className="btn" aria-pressed={!!lab?.followed} onClick={() => follow(labOwner, !lab?.followed)}>
              {lab?.followed ? 'Following' : 'Follow lab'}
            </button>
          ) : null}
        </div>
        {channel === 'labs' ? <LabsDirectory labs={labs.data?.labs ?? []} onFollow={follow} onOpen={(o) => go(`lab:${o}`)} /> : null}
        {channel !== 'labs' && feed.data ? <Freshness data={feed.data} onRefresh={refresh} /> : null}
        {feed.error ? <ErrorNotice error={feed.error} /> : null}
        {channel !== 'labs' && feed.data && feed.data.enabled ? (
          feed.data.items.length ? (
            <ol className="feed-list">
              {feed.data.items.map((item, index) => (
                <FeedRow key={item.repo_id} item={item} rank={index + 1} showReasons={channel === 'for-you' || channel === 'quantizations'} onDismiss={dismiss} />
              ))}
            </ol>
          ) : feed.data.refreshing ? (
            <p className="muted" aria-busy="true">
              Fetching the list from Hugging Face…
            </p>
          ) : (
            <EmptyFeed channel={channel} />
          )
        ) : null}
      </section>
    </div>
  );
}

function Freshness({ data, onRefresh }: { data: DiscoverResponse; onRefresh: () => void }) {
  if (!data.enabled)
    return (
      <Notice tone="info" title="Discover is off.">
        LLM Ark is not contacting Hugging Face for listings. Turn it on in Settings.
      </Notice>
    );
  return (
    <div className="stack-sm">
      {data.error ? (
        <Notice tone="warn" title={data.fetched_at ? `Hugging Face unreachable. Showing the list from ${ago(data.fetched_at)}.` : data.error.message}>
          Your archive is unaffected. Try again when the server is back online.
        </Notice>
      ) : null}
      <div className="freshness" role="status">
        <span>
          {data.demo
            ? 'Demo listing (fictional labs).'
            : data.refreshing
              ? 'Refreshing from Hugging Face…'
              : data.fetched_at
                ? `Listing from Hugging Face, ${ago(data.fetched_at)}.`
                : 'Not fetched yet.'}
        </span>
        {!data.demo ? (
          <button className="linkish" onClick={onRefresh} disabled={data.refreshing}>
            Refresh
          </button>
        ) : null}
      </div>
    </div>
  );
}

function FeedRow({ item, rank, showReasons, onDismiss }: { item: DiscoverItem; rank: number; showReasons: boolean; onDismiss: (i: DiscoverItem) => void }) {
  const [owner, name] = item.repo_id.split('/');
  const t = item.taxonomy;
  const facts = [
    params(item.params),
    item.size_estimate ? `≈ ${bytes(item.size_estimate)} at BF16` : null,
    item.pipeline === 'image-text-to-text' ? 'vision + text' : item.pipeline === 'text-generation' ? 'text' : item.pipeline,
    t.base_relation === 'quantized' ? `${t.quant_kind} build of ${t.release_id}` : null,
    `${compact(item.downloads)} downloads`,
    `${compact(item.likes)} likes`,
    item.created_at ? `released ${ago(item.created_at)}` : null,
    item.license,
    item.gated ? 'gated' : null,
  ].filter(Boolean);
  return (
    <li className="feed-row">
      <span className="rank" aria-hidden="true">
        {rank}
      </span>
      <div className="feed-main">
        <div className="feed-title">
          <span className="feed-name">{name}</span>
          <span className="muted"> · {t.lab_name !== owner ? `${t.lab_name} (${owner})` : owner}</span>
        </div>
        <div className="feed-facts">{facts.join(' · ')}</div>
        {showReasons && item.reasons.length ? <div className="feed-reasons">{item.reasons.join(' · ')}</div> : null}
      </div>
      <div className="feed-actions">
        {item.archive_state === 'saved' ? (
          <Link className="btn small" to={`/library/${item.repo_id}`}>
            In your archive
          </Link>
        ) : item.archive_state === 'queued' ? (
          <Link className="btn small" to="/transfers">
            Queued
          </Link>
        ) : (
          <>
            <Link className="btn small" to={`/add?repo=${encodeURIComponent(item.repo_id)}&lookup=1`}>
              Add…<span className="visually-hidden"> {item.repo_id}</span>
            </Link>
            {item.archive_state === 'release_saved' ? (
              <Link className="btn small quiet" to={`/library/${item.release_saved_as[0]}`}>
                Another build saved
              </Link>
            ) : null}
            <button className="btn small quiet" onClick={() => onDismiss(item)}>
              Not interested<span className="visually-hidden"> in {item.repo_id}</span>
            </button>
          </>
        )}
      </div>
    </li>
  );
}

function EmptyFeed({ channel }: { channel: string }) {
  if (channel === 'quantizations')
    return <p className="muted">No new quantized builds of the releases you keep. Save an original model first, or check back later.</p>;
  if (channel === 'for-you')
    return <p className="muted">Nothing new to suggest right now. Follow a few labs under All labs to widen the net.</p>;
  return <p className="muted">Nothing in this list right now.</p>;
}

function LabsDirectory({ labs, onFollow, onOpen }: { labs: Lab[]; onFollow: (owner: string, on: boolean) => void; onOpen: (owner: string) => void }) {
  return (
    <table className="files labs-table">
      <caption className="visually-hidden">Labs on Hugging Face</caption>
      <thead>
        <tr>
          <th scope="col">Lab</th>
          <th scope="col" className="num">
            In your archive
          </th>
          <th scope="col">
            <span className="visually-hidden">Actions</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {labs.map((l) => (
          <tr key={l.owner}>
            <td>
              <button className="linkish" onClick={() => onOpen(l.owner)}>
                {l.name}
              </button>
              {l.name !== l.owner ? <span className="xs muted"> {l.owner}</span> : null}
            </td>
            <td className="num">{l.in_archive ? plural(l.in_archive, 'build') : '—'}</td>
            <td className="lab-actions">
              <button className="btn small" aria-pressed={l.followed} onClick={() => onFollow(l.owner, !l.followed)}>
                {l.followed ? 'Following' : 'Follow'}
                <span className="visually-hidden"> {l.name}</span>
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

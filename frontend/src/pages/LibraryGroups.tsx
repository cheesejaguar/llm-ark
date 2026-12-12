// Grouped Library: lab → family + version → release → builds (original and quantizations).
import { useMemo, useState, type MouseEvent } from 'react';
import { Link } from 'react-router-dom';
import type { ModelSummary } from '../api';
import { StatusLabel } from '../components/Status';
import { bytes, plural } from '../format';

interface Release {
  id: string;
  label: string;
  builds: ModelSummary[];
}
interface VersionGroup {
  key: string;
  title: string;
  releases: Release[];
}
interface LabGroup {
  key: string;
  name: string;
  versions: VersionGroup[];
  count: number;
  bytes: number;
}

function versionKey(v: string): number[] {
  return (v.match(/\d+/g) ?? []).slice(0, 3).map(Number);
}
function compareVersionsDesc(a: string, b: string): number {
  const x = versionKey(a);
  const y = versionKey(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (y[i] ?? -1) - (x[i] ?? -1);
    if (d) return d;
  }
  return b.localeCompare(a);
}

export function buildLabel(m: ModelSummary): string {
  if (m.local_only) return 'Local import';
  const t = m.taxonomy;
  if (t.quant_kind === 'original') return t.quant_levels.length ? `Original · ${t.quant_levels.join(', ')}` : 'Original weights';
  if (t.quant_levels.length && !(t.quant_levels.length === 1 && t.quant_levels[0] === t.quant_kind)) {
    const shown = t.quant_levels.slice(0, 3).join(', ');
    return `${t.quant_kind} · ${shown}${t.quant_levels.length > 3 ? ` +${t.quant_levels.length - 3}` : ''}`;
  }
  return t.quant_kind;
}

export function groupModels(models: ModelSummary[]): LabGroup[] {
  const labs = new Map<string, LabGroup>();
  for (const m of models) {
    const t = m.taxonomy;
    let lab = labs.get(t.lab);
    if (!lab) {
      lab = { key: `lab:${t.lab}`, name: t.lab_name, versions: [], count: 0, bytes: 0 };
      labs.set(t.lab, lab);
    }
    lab.count += 1;
    lab.bytes += m.revisions ? m.bytes : 0;
    const vkey = `${t.lab}|${t.family}|${t.version}`;
    let ver = lab.versions.find((v) => v.key === vkey);
    if (!ver) {
      ver = { key: vkey, title: [t.family, t.version].filter(Boolean).join(' '), releases: [] };
      lab.versions.push(ver);
    }
    let rel = ver.releases.find((r) => r.id === t.release_id);
    if (!rel) {
      rel = { id: t.release_id, label: t.release_label, builds: [] };
      ver.releases.push(rel);
    }
    rel.builds.push(m);
  }
  const out = [...labs.values()].sort((a, b) => a.name.localeCompare(b.name));
  for (const lab of out) {
    lab.versions.sort((a, b) => {
      const [, fa, va] = a.key.split('|');
      const [, fb, vb] = b.key.split('|');
      return fa.localeCompare(fb) || compareVersionsDesc(va, vb);
    });
    for (const v of lab.versions) {
      v.releases.sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
      for (const r of v.releases) {
        r.builds.sort((a, b) => Number(b.taxonomy.quant_kind === 'original') - Number(a.taxonomy.quant_kind === 'original') || a.repo_id.localeCompare(b.repo_id));
      }
    }
  }
  return out;
}

export function GroupedTable({
  models,
  selected,
  search,
  offline,
  onOpen,
  ageText,
  stale,
}: {
  models: ModelSummary[];
  selected: string | null;
  search: string;
  offline: boolean;
  onOpen: (m: ModelSummary) => void;
  ageText: (m: ModelSummary) => string;
  stale: (m: ModelSummary) => boolean;
}) {
  const groups = useMemo(() => groupModels(models), [models]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const toggle = (key: string) =>
    setCollapsed((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const rowClick = (e: MouseEvent<HTMLTableRowElement>, m: ModelSummary) => {
    if ((e.target as HTMLElement).closest('a,button')) return;
    onOpen(m);
  };
  return (
    <table className="models grouped">
      <caption className="visually-hidden">Saved models grouped by lab, family and version, with each release's builds and quantizations.</caption>
      <thead>
        <tr>
          <th scope="col" className="col-model">
            Lab · family · release · build
          </th>
          <th scope="col" className="num col-revs">
            Revisions
          </th>
          <th scope="col" className="num col-size">
            Size
          </th>
          <th scope="col" className="col-status">
            Status
          </th>
          <th scope="col" className="col-verified">
            Last verified
          </th>
        </tr>
      </thead>
      {groups.map((lab) => {
        const labOpen = !collapsed.has(lab.key);
        return (
          <tbody key={lab.key}>
            <tr className="g-lab">
              <th scope="rowgroup" colSpan={5}>
                <button type="button" className="disclosure" aria-expanded={labOpen} onClick={() => toggle(lab.key)}>
                  <span className="caret" aria-hidden="true" />
                  {lab.name}
                </button>
                {' '}
                <span className="g-meta">
                  {plural(lab.count, 'build')}
                  {lab.bytes ? ` · ${bytes(lab.bytes)}` : ''}
                </span>
              </th>
            </tr>
            {labOpen
              ? lab.versions.map((ver) => {
                  const verOpen = !collapsed.has(ver.key);
                  return [
                    <tr className="g-ver" key={ver.key}>
                      <th scope="rowgroup" colSpan={5}>
                        <button type="button" className="disclosure" aria-expanded={verOpen} onClick={() => toggle(ver.key)}>
                          <span className="caret" aria-hidden="true" />
                          {ver.title}
                        </button>
                        {' '}
                <span className="g-meta">{plural(ver.releases.length, 'release')}</span>
                      </th>
                    </tr>,
                    ...(verOpen
                      ? ver.releases.flatMap((rel) => {
                          const single = rel.builds.length === 1;
                          return [
                          ...(single
                            ? []
                            : [
                                <tr className="g-rel" key={`${ver.key}|${rel.id}`}>
                                  <th scope="rowgroup" colSpan={5}>
                                    {rel.label}
                                    {' '}
                <span className="g-meta">
                                      {rel.builds.length} builds of {rel.id}
                                    </span>
                                  </th>
                                </tr>,
                              ]),
                          ...rel.builds.map((m) => {
                            const isSel = selected === m.repo_id;
                            return (
                              <tr key={m.repo_id} className={`g-build ${single ? 'single' : ''} ${isSel ? 'selected' : ''}`} onClick={(e) => rowClick(e, m)}>
                                <td className="col-model">
                                  <Link className="model-link" to={`/library/${m.repo_id}${search}`} aria-current={isSel ? 'true' : undefined} data-repo={m.repo_id}>
                                    {single ? rel.label : buildLabel(m)}
                                    <span className="visually-hidden"> ({m.repo_id})</span>
                                  </Link>
                                  <div className="owner">{single ? `${buildLabel(m)} · ${m.repo_id}` : m.repo_id}</div>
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
                          }),
                          ];
                        })
                      : []),
                  ];
                })
              : null}
          </tbody>
        );
      })}
    </table>
  );
}

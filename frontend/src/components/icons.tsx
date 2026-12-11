// One consistent hand-drawn icon set: 20px grid, 1.6 stroke, round joins.
import type { SVGProps } from 'react';

type P = SVGProps<SVGSVGElement>;
const base = { viewBox: '0 0 20 20', fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;

export const LibraryIcon = (p: P) => (
  <svg {...base} {...p}><rect x="3" y="3.5" width="14" height="13" rx="1.5" /><path d="M3 8h14M3 12.5h14M7.5 8v8.5" /></svg>
);
export const TransfersIcon = (p: P) => (
  <svg {...base} {...p}><path d="M10 3.5v9M6.5 9 10 12.5 13.5 9" /><path d="M4 15.5h12" /></svg>
);
export const DiscoverIcon = (p: P) => (
  <svg {...base} {...p}><circle cx="10" cy="10" r="6.5" /><path d="m12.8 7.2-1.6 4-4 1.6 1.6-4z" /></svg>
);
export const SettingsIcon = (p: P) => (
  <svg {...base} {...p}><path d="M4 6h7M15 6h1M4 14h1M9 14h7" /><circle cx="13" cy="6" r="2" /><circle cx="7" cy="14" r="2" /></svg>
);
export const SearchIcon = (p: P) => (
  <svg {...base} {...p}><circle cx="8.5" cy="8.5" r="5" /><path d="m12.5 12.5 4 4" /></svg>
);
export const CopyIcon = (p: P) => (
  <svg {...base} {...p}><rect x="7" y="7" width="9.5" height="9.5" rx="1.5" /><path d="M13 4.5H5A1.5 1.5 0 0 0 3.5 6v8" /></svg>
);
export const CheckIcon = (p: P) => (
  <svg {...base} {...p}><path d="m4.5 10.5 3.5 3.5 7.5-8" /></svg>
);
export const CloseIcon = (p: P) => (
  <svg {...base} {...p}><path d="m5 5 10 10M15 5 5 15" /></svg>
);
export const BackIcon = (p: P) => (
  <svg {...base} {...p}><path d="M12 4.5 6.5 10l5.5 5.5" /></svg>
);
export const PlusIcon = (p: P) => (
  <svg {...base} {...p}><path d="M10 4.5v11M4.5 10h11" /></svg>
);
export const SortIcon = ({ dir, ...p }: P & { dir?: 'asc' | 'desc' | null }) => (
  <svg {...base} {...p}>{dir === 'asc' ? <path d="m6 12 4-4 4 4" /> : dir === 'desc' ? <path d="m6 8 4 4 4-4" /> : <path d="m6.5 8 3.5-3 3.5 3M6.5 12l3.5 3 3.5-3" />}</svg>
);
export const WarnIcon = (p: P) => (
  <svg {...base} {...p}><path d="M10 3.5 17 16H3z" /><path d="M10 8.5v3.5M10 14.2v.1" /></svg>
);
export const XCircleIcon = (p: P) => (
  <svg {...base} {...p}><circle cx="10" cy="10" r="6.5" /><path d="m7.5 7.5 5 5M12.5 7.5l-5 5" /></svg>
);
export const DotIcon = (p: P) => (
  <svg {...base} {...p}><circle cx="10" cy="10" r="2.5" fill="currentColor" /></svg>
);

export function ArkMark({ title, ...p }: P & { title?: string }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" role={title ? 'img' : undefined} aria-hidden={title ? undefined : true} {...p}>
      {title ? <title>{title}</title> : null}
      <path d="M3.5 18.5h25l-3.2 7a2 2 0 0 1-1.8 1.2H8.5a2 2 0 0 1-1.8-1.2z" fill="var(--copper)" />
      <path d="M9 18.5v-6.5l7-5 7 5v6.5" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
      <path d="M13.5 18.5v-4h5v4" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  );
}

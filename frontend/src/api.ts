// Same-origin JSON client. The CSRF token lives in memory only (never localStorage).

export class ApiError extends Error {
  status: number;
  code: string;
  hint?: string;
  details?: unknown;
  constructor(status: number, code: string, message: string, hint?: string, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.hint = hint;
    this.details = details;
  }
}

let csrfToken: string | null = null;
let onAuthLost: (() => void) | null = null;

export function setCsrf(token: string | null) {
  csrfToken = token;
}
export function setAuthLostHandler(fn: () => void) {
  onAuthLost = fn;
}

export async function api<T = unknown>(path: string, init: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const method = init.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (init.body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      credentials: 'same-origin',
      signal: init.signal,
    });
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    throw new ApiError(0, 'network', 'LLM Ark is not responding. Check that the container is running.');
  }
  const type = res.headers.get('content-type') ?? '';
  const data = type.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) {
    const e = (data && typeof data === 'object' && 'error' in data ? (data as { error: Record<string, unknown> }).error : null) ?? {};
    if (res.status === 401 && e.code === 'auth_required') onAuthLost?.();
    throw new ApiError(
      res.status,
      String(e.code ?? 'error'),
      String(e.message ?? `Request failed (${res.status}).`),
      e.hint ? String(e.hint) : undefined,
      e.details,
    );
  }
  return data as T;
}

// ---------- shared types (mirror backend payloads) ----------
export type Status =
  | 'intact'
  | 'intact_upstream_gone'
  | 'unverified'
  | 'missing'
  | 'damaged'
  | 'downloading'
  | 'queued'
  | 'verifying'
  | 'repairing'
  | 'exporting'
  | 'failed'
  | 'canceled'
  | 'empty';

export interface Progress {
  bytes_done?: number;
  bytes_total?: number;
  phase?: string | null;
  state?: string;
  job_id?: number;
  rate_bps?: number | null;
  eta_seconds?: number | null;
}

export interface ModelSummary {
  local_only?: boolean;
  repo_id: string;
  owner: string;
  name: string;
  tags: string[];
  license: string | null;
  gated: boolean;
  revisions: number;
  bytes: number;
  status: Status;
  status_detail: string | null;
  last_verified_at: number | null;
  latest_commit: string | null;
  added_at: number;
  upstream_state: string | null;
  upstream_checked_at: number | null;
  progress: Progress | null;
  last_error: { code: string; message: string; job_id: number } | null;
  taxonomy: Taxonomy;
  grouping_overridden: boolean;
}

export interface StorageSummary {
  state: string;
  headline: string;
  detail: string;
  free_bytes: number | null;
  total_bytes: number | null;
  label: string | null;
  archive_id: string | null;
  can_write: boolean;
}

export interface LibraryResponse {
  models: ModelSummary[];
  totals: { models: number; bytes: number; attention: number; active_jobs: number };
  storage: StorageSummary;
  recent_failures: { job_id: number; repo_id: string; kind: string; code: string; message: string; at: number }[];
  demo: boolean;
}

export interface Snapshot {
  local_only?: boolean;
  id: number;
  commit: string;
  requested_ref: string | null;
  state: string;
  rel_path: string;
  path: string;
  payload_path: string;
  bytes: number;
  files: number;
  license: string | null;
  published_at: number | null;
  resolved_at: number | null;
  verified_at: number | null;
  verify_method: string | null;
  verify_origin: string | null;
  verify_result: string | null;
  verify_counts: { verified: number | null; missing: number | null; damaged: number | null };
  problems: { path: string; status: string; reason: string | null }[];
  notes: string[];
}

export interface Job {
  id: number;
  kind: 'archive' | 'verify' | 'repair' | 'export';
  repo_id: string;
  commit_sha: string | null;
  requested_ref: string | null;
  state: 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled';
  phase: string | null;
  bytes_total: number | null;
  bytes_done: number;
  files_total: number | null;
  files_done: number;
  rate_bps: number | null;
  eta_seconds: number | null;
  error_code: string | null;
  error_message: string | null;
  result: Record<string, unknown> | null;
  attempts: number;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  waiting_for?: string;
  plan?: { license?: string | null; total_bytes?: number; file_count?: number; largest_file?: { path: string; size: number } };
}

export interface ModelDetail extends ModelSummary {
  siblings: Sibling[];
  snapshots: Snapshot[];
  jobs: Job[];
  quarantined: { id: number; commit_sha: string; reason: string; bytes: number; created_at: number }[];
  upstream: { state: string | null; checked_at: number | null; commit: string | null; message: string | null };
}

export interface FileRow {
  path: string;
  size: number;
  sha256?: string;
  hub_hash?: string;
  hub_hash_kind?: string;
  status: 'verified' | 'missing' | 'damaged' | 'unsafe' | 'unchecked';
  reason?: string | null;
}

export interface Preview {
  reuse?: { bytes: number; additional_bytes: number; clone: boolean; import_bytes: number };
  preview_id: string;
  repo_id: string;
  requested_ref: string;
  resolved_commit: string;
  last_modified: string | null;
  license: string | null;
  access: 'public' | 'gated' | 'private';
  token_used: boolean;
  files: { path: string; size: number; lfs: boolean }[];
  file_count: number;
  total_bytes: number;
  largest_file: { path: string; size: number };
  weights: { formats: { format: string; bytes: number }[]; variants: { name: string; files: number; bytes: number }[]; weight_bytes: number; note: string | null };
  duplicate: 'new' | 'saved' | 'queued' | 'other_revisions';
  saved_revisions: { commit: string; published_at: number; bytes: number }[];
  active_job_id: number | null;
  space: { ok: boolean; warnings: string[]; free_bytes: number | null; required_bytes: number };
  storage: { state: string; headline: string; can_write: boolean };
  target_path: string;
  payload_path: string;
  complete_repo: boolean;
}

// ---------- taxonomy and discover ----------
export interface Taxonomy {
  lab: string;
  lab_name: string;
  family: string;
  version: string;
  release_id: string;
  release_label: string;
  quant_kind: string;
  quant_levels: string[];
  base_relation: string | null;
  source: 'manual' | 'hub' | 'card' | 'name';
}

export interface Sibling {
  repo_id: string;
  quant_kind: string;
  quant_levels: string[];
  revisions: number;
  bytes: number;
}

export interface DiscoverItem {
  repo_id: string;
  author: string;
  created_at: number | null;
  downloads: number;
  likes: number;
  trending: number;
  pipeline: string | null;
  gated: boolean;
  params: number | null;
  license: string | null;
  taxonomy: Pick<Taxonomy, 'lab' | 'lab_name' | 'family' | 'version' | 'release_id' | 'release_label' | 'quant_kind' | 'base_relation'>;
  archive_state: 'saved' | 'queued' | 'release_saved' | 'new';
  release_saved_as: string[];
  size_estimate: number | null;
  followed: boolean;
  reasons: string[];
  score?: number;
}

export interface DiscoverResponse {
  channel: string;
  items: DiscoverItem[];
  enabled: boolean;
  fetched_at: number | null;
  stale: boolean;
  refreshing: boolean;
  error: { code: string; message: string; at: number } | null;
  demo?: boolean;
}

export interface Lab {
  owner: string;
  name: string;
  followed: boolean;
  in_archive: number;
}

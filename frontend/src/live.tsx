// Live updates: Server-Sent Events with a bounded polling fallback.
// Components read `tick` counters to refetch and `progress` for in-place byte updates.
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

export interface LiveProgress {
  job_id: number;
  repo_id: string;
  phase?: string;
  bytes_done: number;
  bytes_total?: number | null;
  files_done?: number;
  rate_bps?: number | null;
  eta_seconds?: number | null;
  active?: { path: string; bytes_done: number; bytes_total: number }[];
  at: number;
}

interface LiveState {
  libraryTick: number;
  jobsTick: number;
  storageTick: number;
  discoverTick: number;
  progress: Record<number, LiveProgress>;
  mode: 'live' | 'polling' | 'connecting';
}

const LiveContext = createContext<LiveState>({ libraryTick: 0, jobsTick: 0, storageTick: 0, discoverTick: 0, progress: {}, mode: 'connecting' });

export function LiveProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const [libraryTick, setLibraryTick] = useState(0);
  const [jobsTick, setJobsTick] = useState(0);
  const [storageTick, setStorageTick] = useState(0);
  const [discoverTick, setDiscoverTick] = useState(0);
  const [progress, setProgress] = useState<Record<number, LiveProgress>>({});
  const [mode, setMode] = useState<LiveState['mode']>('connecting');
  const failures = useRef<number[]>([]);
  const pending = useRef<number | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let source: EventSource | null = null;
    let pollTimer: number | null = null;
    let retryTimer: number | null = null;
    let closed = false;
    let opened = false;

    const bumpSoon = () => {
      if (pending.current !== null) return;
      pending.current = window.setTimeout(() => {
        pending.current = null;
        setLibraryTick((t) => t + 1);
        setJobsTick((t) => t + 1);
      }, 250);
    };

    const startPolling = () => {
      setMode('polling');
      setProgress({});
      if (pollTimer) return;
      pollTimer = window.setInterval(() => {
        setLibraryTick((t) => t + 1);
        setJobsTick((t) => t + 1);
        setStorageTick((t) => t + 1);
      }, 5000);
      // Keep trying to get back to a live stream once a minute.
      retryTimer = window.setTimeout(connect, 60_000);
    };

    const stopPolling = () => {
      if (pollTimer) window.clearInterval(pollTimer);
      pollTimer = null;
      if (retryTimer) window.clearTimeout(retryTimer);
      retryTimer = null;
    };

    function connect() {
      if (closed) return;
      source?.close();
      source = new EventSource('/api/events');
      source.onopen = () => {
        setMode('live');
        failures.current = [];
        const reconnecting = opened || pollTimer !== null;
        opened = true;
        stopPolling();
        if (!reconnecting) return;
        // Reconnected: refetch everything so nothing missed while away is lost.
        setLibraryTick((t) => t + 1);
        setJobsTick((t) => t + 1);
        setStorageTick((t) => t + 1);
      };
      source.addEventListener('progress', (ev) => {
        const data = JSON.parse((ev as MessageEvent).data);
        // The supervisor runs a single job at a time.
        setProgress({ [data.job_id]: { ...data, at: Date.now() } });
      });
      source.addEventListener('discover', () => setDiscoverTick((t) => t + 1));
      source.addEventListener('job', (ev) => {
        const { job_id } = JSON.parse((ev as MessageEvent).data);
        setProgress((p) => p[job_id] ? {} : p);
        bumpSoon();
      });
      source.addEventListener('library', () => bumpSoon());
      source.addEventListener('storage', () => {
        setStorageTick((t) => t + 1);
        bumpSoon();
      });
      source.onerror = () => {
        const now = Date.now();
        failures.current = [...failures.current.filter((t) => now - t < 30_000), now];
        if (source?.readyState === EventSource.CLOSED || failures.current.length >= 3) {
          source?.close();
          startPolling();
        }
      };
    }

    connect();
    return () => {
      closed = true;
      source?.close();
      stopPolling();
      if (pending.current) window.clearTimeout(pending.current);
      pending.current = null;
    };
  }, [enabled]);

  const value = useMemo(
    () => ({ libraryTick, jobsTick, storageTick, discoverTick, progress, mode }),
    [libraryTick, jobsTick, storageTick, discoverTick, progress, mode],
  );
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

export function useLive() {
  return useContext(LiveContext);
}

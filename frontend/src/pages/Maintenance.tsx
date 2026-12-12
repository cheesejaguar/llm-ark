import { useState, type FormEvent } from 'react';
import { api } from '../api';
import { ErrorNotice, useAsync, useToast } from '../components/ui';
import { dateTime } from '../format';
import { useLive } from '../live';

interface Schedule {
  frequency: 'off' | 'weekly' | 'monthly';
  weekday: number;
  day: number;
  hour: number;
  hours: number;
  paused: boolean;
  watch: boolean;
  low_percent: number;
  discord: boolean;
  ntfy: boolean;
  unraid: boolean;
}
interface Status {
  schedule: Schedule;
  available: Record<'discord' | 'ntfy', boolean>;
  sweep: null | { checked: number; issues: number; started: number; finished: number | null };
  alerts: { at: number; message: string; failed: string[] }[];
}

export function Maintenance() {
  const live = useLive();
  const [refresh, setRefresh] = useState(0);
  const { data, error, setData } = useAsync(signal => api<Status>('/api/maintenance', { signal }), [live.jobsTick, refresh]);
  const [draft, setDraft] = useState<Schedule | null>(null);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const toast = useToast();
  const s = draft ?? data?.schedule;
  if (!s || !data) return <ErrorNotice error={error} />;
  const edit = (patch: Partial<Schedule>) => setDraft({ ...s, ...patch });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setFailure(null);
    try {
      setData(await api<Status>('/api/maintenance', { method: 'PUT', body: s }));
      setDraft(null);
      setRefresh(n => n + 1);
      toast('Maintenance settings saved');
    } catch (err) {
      setFailure(err);
    } finally {
      setSaving(false);
    }
  };
  const options = (count: number, offset = 0, suffix = '') => Array.from({ length: count }, (_, i) =>
    <option key={i} value={i + offset}>{suffix === ':00' ? String(i).padStart(2, '0') : i + offset}{suffix}</option>);
  return (
    <section className="settings-section" aria-labelledby="maintenance-title">
      <h2 id="maintenance-title">Integrity checks and alerts</h2>
      <form className="stack" onSubmit={save}>
        <fieldset className="stack" disabled={saving}>
          <div className="maintenance-grid">
            <label><span className="field-label">Verify all revisions</span>
              <select value={s.frequency} onChange={e => edit({ frequency: e.target.value as Schedule['frequency'], paused: false })}>
                <option value="off">Manual only</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option>
              </select>
            </label>
            {s.frequency === 'weekly' ? <label><span className="field-label">Day of week</span>
              <select value={s.weekday} onChange={e => edit({ weekday: +e.target.value })}>
                {['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'].map((name, i) => <option key={name} value={i}>{name}</option>)}
              </select>
            </label> : s.frequency === 'monthly' ? <label><span className="field-label">Day of month</span>
              <select value={s.day} onChange={e => edit({ day: +e.target.value })}>{options(28, 1)}</select>
            </label> : null}
            {s.frequency !== 'off' ? <>
              <label><span className="field-label">Start time (UTC)</span>
                <select value={s.hour} onChange={e => edit({ hour: +e.target.value })}>{options(24, 0, ':00')}</select>
              </label>
              <label><span className="field-label">Window in hours</span>
                <select value={s.hours} onChange={e => edit({ hours: +e.target.value })}>{options(24, 1)}</select>
              </label>
            </> : null}
          </div>
          {s.frequency !== 'off' ? <div className="stack-sm">
            <p className="hint">Checks run one revision at a time. The current check can finish after the window closes. Unfinished rounds continue in the next daily window.</p>
            <label className="row"><input type="checkbox" checked={s.paused} onChange={e => edit({ paused: e.target.checked })} />Pause after the current revision</label>
            <label className="row"><input type="checkbox" checked={s.watch} onChange={e => edit({ watch: e.target.checked })} />Check saved models from followed labs on the Hub</label>
            <p className="hint">Optional. Contacts Hugging Face with your configured access and alerts you if a repository or branch disappears. No updates are downloaded.</p>
          </div> : null}
          <label><span className="field-label">Alert when free space falls below</span>
            <select value={s.low_percent} onChange={e => edit({ low_percent: +e.target.value })}>
              <option value={0}>Off</option>{options(95, 1, '%')}
            </select>
          </label>
          <div className="stack-sm">
            <h3>Notification destinations</h3>
            <p className="hint">Alerts appear here. Optional destinations receive model names and check results.</p>
            {(['discord', 'ntfy', 'unraid'] as const).map(channel => (
              <div key={channel}>
                <label className="row">
                  <input type="checkbox" checked={s[channel]} disabled={channel !== 'unraid' && !data.available[channel] && !s[channel]}
                    onChange={e => edit({ [channel]: e.target.checked })} />
                  {channel === 'discord' ? 'Discord' : channel === 'ntfy' ? 'ntfy' : 'Unraid notification inbox'}
                </label>
                <p className="hint">{channel === 'unraid' ? 'Run the included host helper to forward alerts to Unraid.' :
                  data.available[channel] ? 'Destination configured in appdata.' : <>Set the HTTPS URL in <code>/config/secrets/{channel}_url</code>.</>}</p>
              </div>
            ))}
          </div>
          <div className="row">
            <button className="btn primary" disabled={!draft} type="submit">{saving ? 'Saving…' : 'Save maintenance settings'}</button>
            {draft ? <button className="btn quiet" type="button" onClick={() => setDraft(null)}>Discard</button> : null}
          </div>
        </fieldset>
      </form>
      <ErrorNotice error={failure ?? error} />
      {data.sweep ? <p className="small">{data.sweep.finished ? 'Finished ' + dateTime(data.sweep.finished) : 'Started ' + dateTime(data.sweep.started)} · {data.sweep.checked} checked · {data.sweep.issues} need attention</p> : null}
      <div className="row"><h3>Recent alerts</h3><button className="btn quiet small" onClick={() => setRefresh(n => n + 1)}>Refresh alerts</button></div>
      {data.alerts.length ? data.alerts.map(alert => <div key={alert.at} className="small">
        <span className="muted">{dateTime(alert.at)}</span> · {alert.message}
        {alert.failed.length ? <p>Delivery failed for {alert.failed.join(', ')}.</p> : null}
      </div>) : <p className="muted small">No alerts recorded.</p>}
    </section>
  );
}

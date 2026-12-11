import { useState, type FormEvent } from 'react';
import { api, ApiError, setCsrf } from '../api';
import { ArkMark } from '../components/icons';
import { ErrorNotice, useTitle } from '../components/ui';

function Brand() {
  return (
    <div>
      <div className="brand">
        <ArkMark /> <span>LLM Ark</span>
      </div>
      <p className="muted small" style={{ marginTop: 6 }}>
        Keep the weights when the cloud goes dark.
      </p>
    </div>
  );
}

export function SetupAdmin({ hasFileCode, onDone }: { hasFileCode: boolean; onDone: () => void }) {
  useTitle('Create admin');
  const [code, setCode] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = confirm.length > 0 && confirm !== password;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (mismatch) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ csrf_token: string }>('/api/setup/admin', { method: 'POST', body: { setup_code: code, username, password } });
      setCsrf(r.csrf_token);
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-wrap">
      <div className="auth-card">
        <Brand />
        <form className="card" onSubmit={submit} noValidate>
          <h1>Create the admin account</h1>
          <p className="small muted">
            {hasFileCode
              ? 'Enter the setup code from the secret file you mounted into the container.'
              : 'For safety, setup needs a one-time code from the server itself. In the Unraid Docker tab, open this container’s Console and run:'}
          </p>
          {!hasFileCode ? (
            <pre className="log" style={{ margin: 0 }}>
              llm-ark setup-code
            </pre>
          ) : null}
          <div>
            <label className="field-label" htmlFor="code">
              Setup code
            </label>
            <input id="code" type="text" autoComplete="one-time-code" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} required />
          </div>
          <div>
            <label className="field-label" htmlFor="username">
              Username
            </label>
            <input id="username" type="text" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
          </div>
          <div>
            <label className="field-label" htmlFor="password">
              Password
            </label>
            <input id="password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} aria-describedby="pw-hint" required />
            <div className="hint" id="pw-hint">
              At least 12 characters. A passphrase works well.
            </div>
          </div>
          <div>
            <label className="field-label" htmlFor="confirm">
              Repeat password
            </label>
            <input id="confirm" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-invalid={mismatch} aria-describedby={mismatch ? 'confirm-error' : undefined} required />
            {mismatch ? (
              <div className="field-error" id="confirm-error">
                The passwords do not match.
              </div>
            ) : null}
          </div>
          <ErrorNotice error={error} />
          <button className="btn primary" type="submit" disabled={busy || !code || !username || password.length < 12 || mismatch}>
            {busy ? 'Creating…' : 'Create admin and sign in'}
          </button>
        </form>
      </div>
    </main>
  );
}

export function Login({ onDone }: { onDone: () => void }) {
  useTitle('Sign in');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ csrf_token: string }>('/api/auth/login', { method: 'POST', body: { username, password } });
      setCsrf(r.csrf_token);
      onDone();
    } catch (err) {
      setError(err);
      if (err instanceof ApiError && err.status === 401) setPassword('');
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className="auth-wrap">
      <div className="auth-card">
        <Brand />
        <form className="card" onSubmit={submit}>
          <h1>Sign in</h1>
          <div>
            <label className="field-label" htmlFor="username">
              Username
            </label>
            <input id="username" type="text" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
          </div>
          <div>
            <label className="field-label" htmlFor="password">
              Password
            </label>
            <input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          <ErrorNotice error={error} />
          <button className="btn primary" type="submit" disabled={busy || !username || !password}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
          <p className="xs muted">
            Forgot it? Run <code>llm-ark reset-password &lt;username&gt;</code> in the container console.
          </p>
        </form>
      </div>
    </main>
  );
}

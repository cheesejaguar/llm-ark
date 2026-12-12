import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, type FileRow, type Snapshot } from '../api';
import { CopyButton, ErrorNotice } from '../components/ui';
import { bytes } from '../format';

// Commands are for a POSIX shell on the machine running the runtime. Never execute them here.
const quote = (s: string) => "'" + s.replaceAll("'", "'\\''") + "'";

function runtimeCommand(runtime: string, file: string, id: string) {
  if (!/^\/[^\x00-\x1f\x7f]+$/.test(file) || file.split('/').includes('..')) return '';
  if (runtime === 'llama.cpp') return 'llama-cli -m ' + quote(file);
  if (runtime === 'LM Studio') return 'lms import ' + quote(file) + ' --copy';
  if (/["\\*?\[\]]/.test(file)) return '';
  // A private temporary Modelfile avoids writing into the archived folder.
  return [
    '(',
    '  model=$(mktemp) || exit 1',
    '  trap \'rm -f "$model"\' EXIT',
    '  printf \'%s\\n\' ' + quote('FROM "' + file + '"') + ' > "$model" &&',
    '  ollama create ark-' + id + ' -f "$model"',
    ')',
  ].join('\n');
}

export function UseModel({ repo, snap, files, canExport, busy }: {
  repo: string; snap: Snapshot; files: FileRow[]; canExport: boolean; busy: boolean;
}) {
  const navigate = useNavigate();
  const [runtime, setRuntime] = useState('Ollama');
  const [root, setRoot] = useState(() => localStorage.getItem('ark-runtime-root') ?? '');
  const [selected, setSelected] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const gguf = files.filter(f => /\.gguf$/i.test(f.path) && !/-\d{5}-of-\d{5}\.gguf$/i.test(f.path) && !/^(.*\/)?mmproj/i.test(f.path));
  const paths = gguf.map(f => f.path);
  if (runtime === 'Ollama' && files.some(f => f.path === 'config.json') && files.some(f => /^[^/]+\.safetensors$/.test(f.path))) paths.push('.');
  const path = paths.includes(selected) ? selected : paths[0];
  const file = root.replace(/\/+$/, '') + '/' + snap.rel_path + '/models/' + repo + (path === '.' ? '' : '/' + path);
  const command = path && root.startsWith('/') ? runtimeCommand(runtime, file, snap.commit.slice(0, 12) + '-' + (paths.indexOf(path) + 1)) : '';
  const startExport = async () => {
    setSaving(true);
    setError(null);
    try {
      const r = await api<{ job: { id: number } }>('/api/jobs', { method: 'POST', body: { kind: 'export', repo_id: repo, commit: snap.commit } });
      navigate('/transfers/' + r.job.id);
    } catch (err) {
      setError(err);
      setSaving(false);
    }
  };
  return (
    <details className="runtime">
      <summary>Use this model</summary>
      <div className="stack-sm">
        <label><span className="field-label">Runtime</span>
          <select value={runtime} onChange={e => setRuntime(e.target.value)}>
            <option>Ollama</option><option>LM Studio</option><option>llama.cpp</option>
          </select>
        </label>
        {path ? <>
          <label><span className="field-label">Weights</span>
            <select value={path} onChange={e => setSelected(e.target.value)}>
              {paths.map(p => <option key={p} value={p}>{p === '.' ? 'Safetensors folder' : p}</option>)}
            </select>
          </label>
          <label><span className="field-label">Archive path on the runtime machine</span>
            <input type="text" placeholder="/mnt/user/ModelArchive" value={root} onChange={e => {
              setRoot(e.target.value);
              localStorage.setItem('ark-runtime-root', e.target.value);
            }} />
          </label>
          <p className="hint">Map the archive read-only. This path stays in this browser. Check runtime support for the model architecture before running the command.</p>
          {command ? <>
            <pre>{command}</pre>
            <div className="row"><CopyButton value={command} label="Copy command" /><span className="muted small">Run in a POSIX shell</span></div>
          </> : root ? <p role="alert">Use an absolute path without traversal, control characters or unsupported filename characters.</p> : null}
        </> : <p className="small">No single-file GGUF{runtime === 'Ollama' ? ' or Safetensors folder with config.json' : ''} detected for this runtime. Export the full file set for manual use.</p>}
        <h3>Independent copy</h3>
        <p className="small">Copy all files to the export share and rehash them there. This takes {bytes(snap.bytes)} of extra space.</p>
        {canExport ? <div><button className="btn" disabled={busy || saving} onClick={startExport}>{saving ? 'Queuing…' : 'Export verified copy'}</button></div>
          : <p className="hint">Map a separate writable folder to <code>/export</code> and set <code>LLM_ARK_EXPORT_DIR</code> to <code>/export</code> to enable.</p>}
        <ErrorNotice error={error} />
      </div>
    </details>
  );
}

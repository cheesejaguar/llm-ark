// The signature detail: one cell per file, sized by bytes, always paired with text counts.
import { Link } from 'react-router-dom';
import type { FileRow } from '../api';
import { bytes, plural } from '../format';

export function IntegrityStrip({
  files,
  checkedLabel,
  filesHref,
}: {
  files: FileRow[];
  checkedLabel: string;
  filesHref: string;
}) {
  const total = files.reduce((n, f) => n + f.size, 0);
  const verified = files.filter((f) => f.status === 'verified').length;
  const missing = files.filter((f) => f.status === 'missing').length;
  const damaged = files.filter((f) => f.status === 'damaged' || f.status === 'unsafe').length;
  const unchecked = files.filter((f) => f.status === 'unchecked').length;
  // Weight by bytes but keep tiny files visible: log-compress very small entries.
  const weight = (size: number) => Math.max(size, total / 400, 1);
  const label =
    `${verified} verified, ${missing} missing, ${damaged} damaged` + (unchecked ? `, ${unchecked} not checked` : '') + ` of ${files.length} files`;
  const problems = missing + damaged;
  return (
    <div className="integrity">
      <div className="integrity-head">
        <span>{plural(files.length, 'file')} by size</span>
        <span>{checkedLabel}</span>
      </div>
      <div className="strip" role="img" aria-label={label}>
        {files.map((f) => (
          <i key={f.path} className={f.status === 'unsafe' ? 'damaged' : f.status} style={{ ['--w' as string]: weight(f.size) }} title={`${f.path} · ${bytes(f.size)} · ${f.status}`} />
        ))}
      </div>
      <div className="strip-scale" aria-hidden="true">
        <span>0</span>
        <span>{bytes(total / 2)}</span>
        <span>{bytes(total)}</span>
      </div>
      <div className="counts">
        <span>
          <b>{verified}</b> verified
        </span>
        <span className={missing ? 'bad-count' : undefined}>
          <b>{missing}</b> missing
        </span>
        <span className={damaged ? 'bad-count' : undefined}>
          <b>{damaged}</b> damaged
        </span>
        {unchecked ? (
          <span>
            <b>{unchecked}</b> not checked
          </span>
        ) : null}
        <Link to={filesHref}>{problems ? `Show the ${plural(problems, 'problem file')}` : 'Show files'}</Link>
      </div>
    </div>
  );
}

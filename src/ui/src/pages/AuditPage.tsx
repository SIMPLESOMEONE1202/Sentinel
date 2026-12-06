import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';
import type { Audit, RunItem, TamperResult } from '../types';
import { EmptyState, ErrorState, LoadingState, Metric, Panel, SectionHeading, StatusBadge } from '../components';

export function AuditPage({ runId, runStatus }: { runId: string; runStatus: RunItem['status'] | 'none' }) {
  const [audit, setAudit] = useState<Audit | null>(null);
  const [tamper, setTamper] = useState<TamperResult | null>(null);
  const [verifiedAt, setVerifiedAt] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<'verify' | 'tamper' | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    if (!runId) { setAudit(null); setLoading(false); setError(''); return; }
    if (runStatus === 'queued' || runStatus === 'running') { setAudit(null); setLoading(false); setError(''); return; }
    setLoading(true); setError('');
    try { setAudit(await api.audit(runId)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load audit data.'); }
    finally { setLoading(false); }
  }, [runId, runStatus]);
  useEffect(() => { setTamper(null); setVerifiedAt(''); void load(); }, [load]);
  async function verify() {
    if (!runId) return;
    setBusy('verify'); setError('');
    try { setAudit(await api.verifyAudit(runId)); setVerifiedAt(new Date().toLocaleString()); setTamper(null); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Audit verification failed.'); }
    finally { setBusy(null); }
  }
  async function demonstrateTamper() {
    if (!runId) return;
    setBusy('tamper'); setError('');
    try { setTamper(await api.tamperDemo(runId)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Tamper demonstration failed.'); }
    finally { setBusy(null); }
  }
  if (!runId) return <EmptyState title="No simulation run selected" detail="Select a saved run to inspect or verify its event chain." />;
  if (runStatus === 'queued' || runStatus === 'running') return <EmptyState title="Audit pending" detail="Integrity verification and portfolio replay are available after the selected run ends." />;
  if (loading) return <LoadingState label="Loading audit record…" />;
  if (error && !audit) return <ErrorState message={error} retry={() => void load()} />;
  if (!audit) return null;
  const report = audit.independent_audit;
  return <div className="page-stack">
    <SectionHeading title="Audit and Integrity" detail="Review the persisted hash chain and independent portfolio replay." >
      <div className="heading-actions"><button className="button button-secondary" onClick={() => void verify()} disabled={busy !== null}>{busy === 'verify' ? 'Verifying…' : 'Verify audit'}</button><button className="button button-warning" onClick={() => void demonstrateTamper()} disabled={busy !== null}>{busy === 'tamper' ? 'Running demo…' : 'Run tamper demonstration'}</button></div>
    </SectionHeading>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <div className="audit-run-strip"><span>Run ID</span><code>{audit.run_id}</code><span>Run status</span><StatusBadge value={audit.run_status} /><span>Days recorded</span><strong>{audit.completed_days} / {audit.total_days}</strong></div>
    <div className="metric-grid metric-grid-four">
      <Metric label="Hash chain" value={audit.integrity.valid ? 'Intact' : 'Invalid'} note={audit.integrity.explanation} tone={audit.integrity.valid ? 'green' : 'red'} />
      <Metric label="Independent audit" value={report ? report.passed ? 'Passed' : 'Failed' : 'Pending'} note={report ? `${report.fill_count} fills replayed` : 'No audit result recorded'} tone={report ? report.passed ? 'green' : 'red' : undefined} />
      <Metric label="Chain events" value={audit.integrity.event_count.toLocaleString('en-IN')} note="Ordered, hashed records" />
      <Metric label="Verification time" value={verifiedAt || 'Not run in this session'} note="Local browser time" />
    </div>
    <Panel title="Integrity record" eyebrow="Stored event chain">
      <dl className="audit-details"><div><dt>Chain head digest</dt><dd><code className="digest-code">{audit.chain_head}</code></dd></div><div><dt>First invalid sequence</dt><dd>{audit.integrity.first_invalid_sequence ?? 'None'}</dd></div><div><dt>First invalid event</dt><dd>{audit.integrity.first_invalid_event_id || 'None'}</dd></div><div><dt>Chain explanation</dt><dd>{audit.integrity.explanation}</dd></div></dl>
    </Panel>
    {report && <Panel title="Independent audit findings" eyebrow={report.passed ? 'Replay passed' : 'Replay reported findings'}>
      {report.findings.length ? <ul className="finding-list">{report.findings.map((finding, index) => <li key={`${index}-${finding}`}>{finding}</li>)}</ul> : <div className="success-callout">Cash, holdings, NAV, fees, lot validity, recorded decisions, and reconstructed portfolio compliance state passed independent checks.</div>}
      {audit.limitations.length > 0 && <details className="limitations"><summary>Audit scope and limitations</summary><ul>{audit.limitations.map(item => <li key={item}>{item}</li>)}</ul></details>}
    </Panel>}
    {tamper && <Panel title="Copy-only tamper demonstration" eyebrow="Original database was not modified" className={tamper.tamper_detected && tamper.original_unchanged ? 'tamper-success' : 'tamper-warning'}>
      <div className="tamper-result"><StatusBadge value={tamper.tamper_detected ? 'TAMPER DETECTED' : 'NOT DETECTED'} /><p>{tamper.explanation}</p><p>Original chain unchanged: <strong>{tamper.original_unchanged ? 'Yes' : 'No'}</strong></p>{tamper.first_invalid_sequence !== null && <p>First invalid sequence: <strong>{tamper.first_invalid_sequence}</strong> · {tamper.first_invalid_event_id}</p>}</div>
    </Panel>}
    {!report && <Panel title="Independent audit" eyebrow="Not yet recorded"><EmptyState title="Audit result pending" detail="Verify after the selected run completes to replay the stored portfolio state." /></Panel>}
  </div>;
}

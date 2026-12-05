import { FormEvent, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Progress, RunItem, Scenario } from '../types';
import { EmptyState, Panel, SectionHeading, StatusBadge } from '../components';

const scenarios: { value: Scenario; label: string; description: string }[] = [
  { value: 'baseline', label: 'Baseline', description: 'Reference market path without a named stress overlay.' },
  { value: 'rate_shock', label: 'Rate shock', description: 'Interest-rate shock and its effect across rate-sensitive holdings.' },
  { value: 'equity_crash', label: 'Equity crash', description: 'Equity market drawdown with elevated volatility.' },
  { value: 'credit_event', label: 'Credit event', description: 'Credit spread and rating stress for configured issuers.' },
  { value: 'liquidity_crunch', label: 'Liquidity crunch', description: 'Reduced instrument capacity and tighter liquidity.' },
  { value: 'restricted_list_shock', label: 'Restricted-list shock', description: 'Additional issuer restrictions layered on the configured schedule.' },
  { value: 'combined_stress', label: 'Combined stress', description: 'Combined rate, equity, credit, and liquidity overlays.' },
];

function toProgress(run: RunItem | null): Progress | null {
  return run ? { run_id: run.run_id, status: run.status, completed_days: run.completed_days, total_days: run.total_days, progress_ratio: run.total_days ? String(run.completed_days / run.total_days) : '0', error: run.error } : null;
}

export function SimulationPage({ run, anyRunActive, onRunCreated, refreshRuns, onCompleted }: { run: RunItem | null; anyRunActive: boolean; onRunCreated: (run: RunItem) => void; refreshRuns: (runId?: string) => Promise<void>; onCompleted: () => void }) {
  const [scenario, setScenario] = useState<Scenario>('baseline');
  const [seedText, setSeedText] = useState('20270104');
  const [adversarial, setAdversarial] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(() => toProgress(run));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const completedNotified = useRef(false);
  const active = anyRunActive || progress?.status === 'queued' || progress?.status === 'running';
  useEffect(() => { setProgress(toProgress(run)); }, [run?.run_id]);

  useEffect(() => {
    if (!progress || !['queued', 'running'].includes(progress.status)) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const latest = await api.progress(progress.run_id);
        if (cancelled) return;
        setProgress(latest);
        setError('');
        if (latest.status === 'completed' && !completedNotified.current) {
          completedNotified.current = true;
          await refreshRuns(latest.run_id);
          onCompleted();
        } else if (latest.status === 'failed') {
          setError(latest.error || 'Simulation failed. Open the run details for more information.');
          await refreshRuns(latest.run_id);
        }
      } catch (cause) { if (!cancelled) setError(cause instanceof Error ? cause.message : 'Unable to read simulation progress.'); }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 900);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [progress?.run_id, progress?.status, onCompleted, refreshRuns]);

  async function submit(event: FormEvent) {
    event.preventDefault(); setError('');
    const normalizedSeed = seedText.trim();
    const seed = Number(normalizedSeed);
    if (!/^\d+$/.test(normalizedSeed) || !Number.isSafeInteger(seed) || seed < 0 || seed > 4294967295) { setError('Seed must be a whole number from 0 to 4,294,967,295.'); return; }
    if (active || submitting) return;
    setSubmitting(true);
    try {
      const created = await api.startRun(scenario, seed, adversarial);
      completedNotified.current = false;
      setProgress(toProgress(created));
      onRunCreated(created);
      await refreshRuns(created.run_id);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to start simulation.'); }
    finally { setSubmitting(false); }
  }

  const selectedScenario = scenarios.find(item => item.value === scenario)!;
  return <div className="page-stack">
    <SectionHeading title="Simulation Control Room" detail="Configure a deterministic synthetic run and monitor persisted progress." />
    <div className="control-layout">
      <Panel title="New simulation run" eyebrow="Scenario configuration">
        <form className="simulation-form" onSubmit={submit}>
          <label className="field">Market scenario<select aria-label="Market scenario" value={scenario} onChange={event => setScenario(event.target.value as Scenario)}>{scenarios.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
          <p className="field-description">{selectedScenario.description}</p>
          <label className="field">Random seed<input aria-label="Simulation seed" type="text" inputMode="numeric" value={seedText} onChange={event => setSeedText(event.target.value)} /></label>
          <label className="toggle-row"><input type="checkbox" checked={adversarial} onChange={event => setAdversarial(event.target.checked)} /><span><strong>Adversarial mode</strong><small>Include deterministic mock malicious proposals for Gate rejection.</small></span></label>
          {anyRunActive && !['queued', 'running'].includes(progress?.status || '') && <div className="inline-note">A different run is active. Select that run in the header to monitor its progress.</div>}
          {error && <div className="inline-error" role="alert">{error}</div>}
          <button className="button button-primary button-wide" type="submit" disabled={active || submitting}>{submitting ? 'Starting…' : active ? 'Simulation in progress' : 'Start simulation'}</button>
        </form>
      </Panel>
      <Panel title="Run progress" eyebrow="Live status">
        {!progress ? <EmptyState title="No selected run" detail="Start a simulation or choose a saved run from the header." /> : <div className="run-progress-content">
          <div className="progress-run-id"><span>Run ID</span><code>{progress.run_id}</code></div>
          <div className="progress-status"><span>Status</span><StatusBadge value={progress.status} /></div>
          <div className="progress-numbers"><strong>{progress.completed_days.toLocaleString('en-IN')}</strong><span>of {progress.total_days.toLocaleString('en-IN')} trading days</span><strong>{Math.round(Number(progress.progress_ratio) * 100)}%</strong></div>
          <progress max={progress.total_days} value={progress.completed_days} aria-label="Simulation progress" />
          {progress.status === 'completed' && <div className="success-callout">Run completed. Portfolio and audit results are ready.</div>}
          {progress.status === 'failed' && <div className="inline-error">{progress.error || 'The run ended with an error.'}</div>}
        </div>}
      </Panel>
    </div>
    <Panel title="Recent runs" eyebrow="Persisted in the local SQLite store">
      {run ? <div className="recent-run"><div><span className="eyebrow">{run.scenario.replaceAll('_', ' ')}</span><strong>{run.run_id}</strong><small>Seed {run.seed} · {run.completed_days} / {run.total_days} days</small></div><StatusBadge value={run.status} /></div> : <EmptyState title="No saved runs" detail="The first simulation will appear here." />}
    </Panel>
  </div>;
}

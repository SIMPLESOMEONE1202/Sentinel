import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from './api';
import type { RunItem } from './types';
import { ErrorState, LoadingState } from './components';
import { OverviewPage } from './pages/OverviewPage';
import { ClientPage } from './pages/ClientPage';
import { DecisionsPage } from './pages/DecisionsPage';
import { SimulationPage } from './pages/SimulationPage';
import { AuditPage } from './pages/AuditPage';

export type PageId = 'overview' | 'clients' | 'decisions' | 'simulation' | 'audit';
const pages: { id: PageId; title: string; path: string }[] = [
  { id: 'overview', title: 'Portfolio Overview', path: '/' },
  { id: 'clients', title: 'Client Details', path: '/clients' },
  { id: 'decisions', title: 'Compliance Decision Explorer', path: '/decisions' },
  { id: 'simulation', title: 'Simulation Control Room', path: '/simulation' },
  { id: 'audit', title: 'Audit and Integrity', path: '/audit' },
];

function routeFromLocation(): { page: PageId; clientId: string | null } {
  const path = window.location.pathname;
  if (path.startsWith('/clients/')) return { page: 'clients', clientId: decodeURIComponent(path.slice('/clients/'.length)) };
  const page = pages.find(item => item.path === path)?.id || 'overview';
  return { page, clientId: null };
}

export default function App() {
  const [route, setRoute] = useState(routeFromLocation);
  const [runs, setRuns] = useState<RunItem[]>([]);
  const [runId, setRunId] = useState('');
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsError, setRunsError] = useState('');
  const currentRun = useMemo(() => runs.find(run => run.run_id === runId) || null, [runs, runId]);
  const anyRunActive = runs.some(run => run.status === 'queued' || run.status === 'running');

  const refreshRuns = useCallback(async (preferRunId?: string) => {
    setRunsError('');
    try {
      const result = await api.runs();
      setRuns(result.items);
      setRunId(existing => {
        const preferred = preferRunId && result.items.some(run => run.run_id === preferRunId) ? preferRunId : '';
        if (preferred) return preferred;
        if (existing && result.items.some(run => run.run_id === existing)) return existing;
        return result.items[0]?.run_id || '';
      });
      setRunsLoading(false);
    } catch (error) {
      setRunsError(error instanceof Error ? error.message : 'Unable to load simulation runs.');
      setRunsLoading(false);
    }
  }, []);

  useEffect(() => { void refreshRuns(); }, [refreshRuns]);
  useEffect(() => {
    const interval = window.setInterval(() => { void refreshRuns(); }, 1000);
    return () => window.clearInterval(interval);
  }, [refreshRuns]);
  useEffect(() => {
    const onPopState = () => setRoute(routeFromLocation());
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const navigate = useCallback((page: PageId, clientId?: string) => {
    const path = page === 'clients' && clientId ? `/clients/${encodeURIComponent(clientId)}` : (pages.find(item => item.id === page)?.path || '/');
    window.history.pushState({}, '', path);
    setRoute({ page, clientId: clientId || null });
  }, []);
  const onRunCompleted = useCallback(() => navigate('overview'), [navigate]);

  const onRunCreated = (run: RunItem) => {
    setRuns(current => [run, ...current.filter(item => item.run_id !== run.run_id)]);
    setRunId(run.run_id);
  };

  const title = pages.find(item => item.id === route.page)?.title || 'Portfolio Overview';
  const pageKey = `${route.page}:${runId}:${currentRun?.status || 'none'}`;
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">S</span><div><strong>Sentinel</strong><small>Portfolio oversight</small></div></div>
      <div className="nav-label">WORKSPACE</div>
      <nav aria-label="Main navigation">
        {pages.map(item => <button key={item.id} className={`nav-item ${route.page === item.id ? 'active' : ''}`} onClick={() => navigate(item.id)} aria-current={route.page === item.id ? 'page' : undefined}>
          <span className={`nav-icon nav-icon-${item.id}`} aria-hidden="true" />{item.title}
        </button>)}
      </nav>
      <div className="sidebar-footer"><span className="live-dot" />Synthetic environment <small>Local demonstration</small></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="mobile-brand">Sentinel</div><div className="breadcrumb">Oversight <span>/</span> {title}</div><label className="run-selector">Active run
        <select aria-label="Active simulation run" value={runId} onChange={event => setRunId(event.target.value)} disabled={runsLoading || runs.length === 0}>
          {runs.length === 0 ? <option value="">No runs yet</option> : runs.map(run => <option key={run.run_id} value={run.run_id}>{run.run_id} · {run.status}</option>)}
        </select>
      </label></header>
      <div className="content-area">
        {runsError && <ErrorState message={runsError} retry={() => { setRunsLoading(true); void refreshRuns(); }} />}
        {runsLoading ? <LoadingState label="Connecting to Sentinel API…" /> : !runsError && <>
          {route.page === 'overview' && <OverviewPage key={pageKey} runId={runId} onOpenClient={id => navigate('clients', id)} onStart={() => navigate('simulation')} />}
          {route.page === 'clients' && <ClientPage key={pageKey} runId={runId} selectedClientId={route.clientId} onSelectClient={id => navigate('clients', id)} />}
          {route.page === 'decisions' && <DecisionsPage key={pageKey} runId={runId} />}
          {route.page === 'simulation' && <SimulationPage key={pageKey} run={currentRun} anyRunActive={anyRunActive} onRunCreated={onRunCreated} refreshRuns={refreshRuns} onCompleted={onRunCompleted} />}
          {route.page === 'audit' && <AuditPage key={pageKey} runId={runId} runStatus={currentRun?.status || 'none'} />}
        </>}
      </div>
    </main>
  </div>;
}

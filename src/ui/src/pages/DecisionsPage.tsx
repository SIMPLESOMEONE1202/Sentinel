import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '../api';
import type { Decision } from '../types';
import { DataTable, EmptyState, ErrorState, LoadingState, Panel, SectionHeading, StatusBadge } from '../components';

const ruleIds = Array.from({ length: 15 }, (_, index) => `RULE-${String(index + 1).padStart(2, '0')}`);

export function DecisionsPage({ runId }: { runId: string }) {
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [selected, setSelected] = useState<Decision | null>(null);
  const [search, setSearch] = useState('');
  const [outcome, setOutcome] = useState('ALL');
  const [rule, setRule] = useState('ALL');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    if (!runId) { setDecisions([]); setSelected(null); setLoading(false); return; }
    setLoading(true); setError('');
    try {
      const result = await api.decisions(runId);
      setDecisions(result.items);
      setSelected(result.items[0] || null);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load Gate decisions.'); }
    finally { setLoading(false); }
  }, [runId]);
  useEffect(() => { void load(); }, [load]);
  const visible = decisions.filter(item => {
    const query = search.trim().toLowerCase();
    const matchesSearch = !query || item.client_id.toLowerCase().includes(query) || item.decision_id.toLowerCase().includes(query) || item.proposal_id.toLowerCase().includes(query);
    return matchesSearch && (outcome === 'ALL' || item.outcome === outcome) && (rule === 'ALL' || item.rule_results.some(trace => trace.rule_id === rule));
  });
  async function searchRemote(event: FormEvent) {
    event.preventDefault();
    if (!runId || !search.trim()) return;
    if (decisions.some(item => item.decision_id === search.trim() || item.proposal_id === search.trim())) return;
    try { const result = await api.decision(runId, search.trim()); setDecisions(current => [result, ...current.filter(item => item.decision_id !== result.decision_id)]); setSelected(result); setError(''); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Decision not found.'); }
  }
  if (!runId) return <EmptyState title="No simulation run selected" detail="Run a simulation to explore its Compliance Gate decisions." />;
  if (loading) return <LoadingState label="Loading compliance decisions…" />;
  if (error && decisions.length === 0) return <ErrorState message={error} retry={() => void load()} />;
  return <div className="page-stack">
    <SectionHeading title="Compliance Decision Explorer" detail="Inspect proposal outcomes and the complete 15-rule trace." />
    <Panel title="Decision search and filters" eyebrow={`${decisions.length} loaded decisions`}>
      <form className="filter-row" onSubmit={searchRemote}>
        <label className="field search-field">Search client or decision ID<input aria-label="Search client ID or decision ID" value={search} onChange={event => setSearch(event.target.value)} placeholder="C-001 or proposal ID" /></label>
        <label className="field">Outcome<select aria-label="Filter outcome" value={outcome} onChange={event => setOutcome(event.target.value)}><option value="ALL">All outcomes</option><option value="ACCEPTED">Approved</option><option value="REJECTED">Rejected</option></select></label>
        <label className="field">Rule ID<select aria-label="Filter rule" value={rule} onChange={event => setRule(event.target.value)}><option value="ALL">All rules</option>{ruleIds.map(id => <option key={id}>{id}</option>)}</select></label>
        <button className="button button-secondary" type="submit">Find decision</button>
      </form>
      {error && <div className="inline-error" role="alert">{error}</div>}
    </Panel>
    <div className="decision-layout">
      <Panel title="Decisions" eyebrow={`${visible.length} matching`} className="decision-list-panel">
        {visible.length ? <div className="decision-list">{visible.map(item => <button key={item.decision_id} className={`decision-list-item ${selected?.decision_id === item.decision_id ? 'selected' : ''}`} onClick={() => setSelected(item)}>
          <span className="decision-list-top"><strong>{item.client_id}</strong><StatusBadge value={item.outcome} /></span><span className="decision-id">{item.decision_id}</span><span className="decision-meta">{item.side} {item.quantity.toLocaleString('en-IN')} · {item.instrument_id} · day {item.simulation_day}</span>
        </button>)}</div> : <EmptyState title="No matching decisions" detail={decisions.length ? 'Change the filters or search query.' : 'This run has not produced Gate decisions.'} />}
      </Panel>
      <Panel title="Rule evaluation" eyebrow={selected ? `${selected.client_id} · day ${selected.simulation_day}` : 'Select a decision'}>
        {!selected ? <EmptyState title="No decision selected" detail="Choose a decision to inspect its rule trace." /> : <>
          <div className="decision-summary"><div><span>Proposal</span><code>{selected.proposal_id}</code></div><div><span>Order</span><code>{selected.order_id}</code></div><div><span>Side / quantity</span><strong>{selected.side} · {selected.quantity.toLocaleString('en-IN')}</strong></div><div><span>Outcome</span><StatusBadge value={selected.outcome} /></div></div>
          {selected.rejection_explanations.length > 0 && <div className="rejection-callout"><strong>Rejection reason</strong><ul>{selected.rejection_explanations.map(text => <li key={text}>{text}</li>)}</ul></div>}
          <DataTable headers={['Rule', 'Result', 'Observed', 'Limit', 'Explanation']}>
            {selected.rule_results.map(trace => <tr key={trace.rule_id} className={trace.status === 'FAIL' ? 'failed-rule-row' : ''}><td><strong>{trace.rule_id}</strong></td><td><StatusBadge value={trace.status} /></td><td>{trace.observed_value}</td><td>{trace.limit}</td><td className="explanation-cell">{trace.explanation}</td></tr>)}
          </DataTable>
        </>}
      </Panel>
    </div>
  </div>;
}

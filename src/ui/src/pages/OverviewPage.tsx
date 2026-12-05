import { useCallback, useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, formatMoney } from '../api';
import type { Audit, BreachList, ClientRow, RunSummary } from '../types';
import { DataTable, EmptyState, ErrorState, LoadingState, Metric, Panel, SectionHeading, StatusBadge } from '../components';

const zoneColors = { GREEN: '#2f766a', AMBER: '#bf8733', RED: '#b64f4b' };
const allocationColors = ['#2f766a', '#578b80', '#a6b7aa', '#d0a75e', '#87969a'];

export function OverviewPage({ runId, onOpenClient, onStart }: { runId: string; onOpenClient: (id: string) => void; onStart: () => void }) {
  const [state, setState] = useState<{ summary: RunSummary; clients: ClientRow[]; breaches: BreachList; audit: Audit } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    if (!runId) { setState(null); setLoading(false); setError(''); return; }
    setLoading(true); setError('');
    try {
      const [summary, clients, breaches, audit] = await Promise.all([
        api.summary(runId), api.clients(runId), api.breaches(runId), api.audit(runId),
      ]);
      setState({ summary, clients: clients.items, breaches, audit });
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load portfolio overview.'); }
    finally { setLoading(false); }
  }, [runId]);
  useEffect(() => { void load(); }, [load]);

  if (loading) return <LoadingState label="Loading portfolio overview…" />;
  if (error) return <ErrorState message={error} retry={() => void load()} />;
  if (!state) return <EmptyState title="No simulation run selected" detail="Create a synthetic run to see portfolio, risk, and compliance data." action={<button className="button button-primary" onClick={onStart}>Open Simulation Control Room</button>} />;
  const { summary, clients, breaches, audit } = state;
  const riskData = [
    { name: 'GREEN', clients: summary.risk_zones.green },
    { name: 'AMBER', clients: summary.risk_zones.amber },
    { name: 'RED', clients: summary.risk_zones.red },
  ];
  const allocationData = Object.entries(summary.asset_allocation).map(([key, value]) => ({ key, name: key.replaceAll('_', ' '), value: value.paise / 100 }));
  const clientBreachCount = breaches.items.filter(item => item.status === 'OPEN').length;
  const uncuredCount = breaches.items.filter(item => item.incident_recorded).length;
  return <div className="page-stack">
    <SectionHeading title="Portfolio Overview" detail={`Synthetic portfolio book · ${summary.scenario.replaceAll('_', ' ')} · seed ${summary.seed}`}>
      <div className="heading-actions"><StatusBadge value={summary.status} /><span className="muted-small">Day {summary.completed_days} of {summary.total_days}</span></div>
    </SectionHeading>
    <div className="metric-grid metric-grid-six">
      <Metric label="Total AUM" value={formatMoney(summary.final_nav)} note="Latest recorded NAV" />
      <Metric label="Clients" value={summary.client_count} note="Synthetic portfolios" />
      <Metric label="Approved proposals" value={summary.approved_decision_count} note={`${summary.executed_trade_count} executed trades`} tone="green" />
      <Metric label="Rejected proposals" value={summary.rejected_decision_count} note="Gate decisions" tone="red" />
      <Metric label="Active breaches" value={clientBreachCount} note={`${uncuredCount} with uncured incident`} tone={clientBreachCount ? 'amber' : undefined} />
      <Metric label="Audit chain" value={audit.integrity.valid ? 'Intact' : 'Failed'} note={`${audit.integrity.event_count.toLocaleString()} events`} tone={audit.integrity.valid ? 'green' : 'red'} />
    </div>
    <div className="chart-grid">
      <Panel title="Portfolio allocation" eyebrow="Latest marked value" className="chart-panel">
        {allocationData.length ? <div className="chart-wrap"><ResponsiveContainer width="100%" height={230}><PieChart><Pie data={allocationData} dataKey="value" nameKey="name" innerRadius={63} outerRadius={91} paddingAngle={2}>{allocationData.map((item, index) => <Cell key={item.key} fill={allocationColors[index % allocationColors.length]} />)}</Pie><Tooltip formatter={(value: number) => `₹${value.toLocaleString('en-IN')}`} /></PieChart></ResponsiveContainer><div className="chart-legend">{allocationData.map((item, index) => <div key={item.key}><span style={{ backgroundColor: allocationColors[index % allocationColors.length] }} />{item.name}<strong>{formatMoney(summary.asset_allocation[item.key])}</strong></div>)}</div></div> : <EmptyState title="Allocation unavailable" detail="A portfolio valuation has not been recorded for this run yet." />}
      </Panel>
      <Panel title="Risk classification" eyebrow="Client count by zone" className="chart-panel">
        <ResponsiveContainer width="100%" height={245}><BarChart data={riskData} margin={{ top: 12, right: 12, bottom: 4, left: -18 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="name" tickLine={false} axisLine={false} /><YAxis allowDecimals={false} tickLine={false} axisLine={false} /><Tooltip /><Bar dataKey="clients" radius={[4, 4, 0, 0]}>{riskData.map(item => <Cell key={item.name} fill={zoneColors[item.name as keyof typeof zoneColors]} />)}</Bar></BarChart></ResponsiveContainer>
      </Panel>
    </div>
    <Panel title="Client portfolios" eyebrow={`${clients.length} records`} action={<span className="muted-small">Select a row for detail</span>}>
      <DataTable headers={['Client', 'Profile', 'Account', 'KYC', 'NAV', 'Risk zone']}>
        {clients.map(client => <tr key={client.client_id} className="clickable-row" onClick={() => onOpenClient(client.client_id)} onKeyDown={event => { if (event.key === 'Enter') onOpenClient(client.client_id); }} tabIndex={0}>
          <td><strong>{client.client_id}</strong><small className="cell-subtitle">{client.name}</small></td><td>{client.profile}</td><td>{client.account_status}</td><td><StatusBadge value={client.kyc_valid ? 'VALID' : 'LAPSED'} /></td><td className="number-cell">{formatMoney(client.nav)}</td><td><StatusBadge value={client.risk_zone} /></td>
        </tr>)}
      </DataTable>
    </Panel>
    <footer className="overview-footnote"><span>Audit digest</span><code title={audit.chain_head}>{audit.chain_head}</code><span className="footnote-spacer" />Open breaches {summary.open_breach_count} · Uncured incidents {summary.uncured_breach_count}</footer>
  </div>;
}

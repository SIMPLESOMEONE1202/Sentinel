import { useCallback, useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, formatMoney } from '../api';
import type { Allocation, Breach, CashFlow, ClientDetail, ClientRow, NavPoint, Policy, Trade } from '../types';
import { DataTable, EmptyState, ErrorState, LoadingState, Panel, SectionHeading, StatusBadge } from '../components';

type DetailBundle = { client: ClientDetail; nav: NavPoint[]; allocation: Allocation; flows: CashFlow[]; trades: Trade[]; breaches: Breach[]; policy: Policy };
const assetNames: Record<string, string> = { equity: 'Equity', debt: 'Debt', gold: 'Gold', cash_liquid: 'Cash + liquid' };

export function ClientPage({ runId, selectedClientId, onSelectClient }: { runId: string; selectedClientId: string | null; onSelectClient: (id: string) => void }) {
  const [clients, setClients] = useState<ClientRow[]>([]);
  const [bundle, setBundle] = useState<DetailBundle | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!runId) { setClients([]); return; }
    api.clients(runId).then(result => setClients(result.items)).catch(cause => setError(cause instanceof Error ? cause.message : 'Unable to load clients.'));
  }, [runId]);
  const load = useCallback(async () => {
    if (!runId || !selectedClientId) { setBundle(null); return; }
    setLoading(true); setError('');
    try {
      const [client, nav, allocation, flows, trades, breaches, policy] = await Promise.all([
        api.client(runId, selectedClientId), api.nav(runId, selectedClientId), api.allocation(runId, selectedClientId),
        api.cashFlows(runId, selectedClientId), api.trades(runId, selectedClientId), api.breaches(runId), api.policy(),
      ]);
      setBundle({ client, nav: nav.points, allocation, flows: flows.items, trades: trades.items, breaches: breaches.items.filter(row => row.client_id === selectedClientId), policy });
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load client detail.'); }
    finally { setLoading(false); }
  }, [runId, selectedClientId]);
  useEffect(() => { void load(); }, [load]);

  if (!runId) return <EmptyState title="No simulation run selected" detail="Start a simulation before opening client portfolio details." />;
  if (error && !selectedClientId) return <ErrorState message={error} />;
  if (loading) return <LoadingState label="Loading client portfolio…" />;
  const comparisonRows = bundle?.allocation.allocation.map(row => {
    const band = bundle.policy.profiles[bundle.client.profile]?.[row.asset_class as 'equity' | 'debt' | 'gold' | 'cash_liquid'];
    return { ...row, band };
  }) || [];
  return <div className="page-stack">
    <SectionHeading title="Client Details" detail="Portfolio positions, flows, and compliance state from the selected run.">
      <label className="field compact-field">Client<select aria-label="Select client" value={selectedClientId || ''} onChange={event => event.target.value && onSelectClient(event.target.value)}><option value="">Choose a client</option>{clients.map(client => <option key={client.client_id} value={client.client_id}>{client.client_id} · {client.name}</option>)}</select></label>
    </SectionHeading>
    {error && <ErrorState message={error} retry={() => void load()} />}
    {!selectedClientId && !error && <EmptyState title="Select a client" detail="Choose a client from the list to inspect holdings, allocation, cash flows, and breaches." />}
    {selectedClientId && bundle && <>
      <div className="client-profile-strip"><div><span className="eyebrow">{bundle.client.client_id}</span><h2>{bundle.client.name}</h2><span className="muted-small">Portfolio profile {bundle.client.profile}</span></div><div className="client-statuses"><StatusBadge value={bundle.client.risk_zone} /><StatusBadge value={bundle.client.account_status} /><StatusBadge value={bundle.client.kyc_valid ? 'KYC VALID' : 'KYC LAPSED'} /></div></div>
      <div className="metric-grid metric-grid-four"><div className="client-value"><span>Portfolio NAV</span><strong>{formatMoney(bundle.client.nav)}</strong></div><div className="client-value"><span>Available cash</span><strong>{formatMoney(bundle.client.cash)}</strong></div><div className="client-value"><span>Holdings</span><strong>{bundle.client.holdings.length}</strong></div><div className="client-value"><span>Open breaches</span><strong>{bundle.client.open_breach_ids.length}</strong></div></div>
      <div className="chart-grid">
        <Panel title="NAV history" eyebrow="Daily recorded value" className="chart-panel">
          {bundle.nav.length ? <ResponsiveContainer width="100%" height={250}><LineChart data={bundle.nav.map(point => ({ day: point.day, value: point.nav.paise, formatted: point.nav }))} margin={{ top: 12, right: 14, bottom: 2, left: -5 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="day" tickLine={false} axisLine={false} tickFormatter={day => `D${day}`} /><YAxis tickLine={false} axisLine={false} tickFormatter={value => `₹${(Number(value) / 10000000).toFixed(1)}L`} /><Tooltip labelFormatter={day => `Trading day ${day}`} formatter={(_value, _name, item) => formatMoney(item.payload.formatted)} /><Line type="monotone" dataKey="value" name="NAV" stroke="#2f766a" strokeWidth={2} dot={false} /></LineChart></ResponsiveContainer> : <EmptyState title="No NAV history" detail="Daily NAV points will appear when the run records portfolio valuations." />}
        </Panel>
        <Panel title="Allocation vs profile" eyebrow="Current weights and configured targets" className="chart-panel">
          {comparisonRows.length ? <>
            <ResponsiveContainer width="100%" height={230}><BarChart data={comparisonRows.map(row => ({ asset: assetNames[row.asset_class] || row.asset_class, current: Number(row.weight) * 100, target: row.band ? Number(row.band.target) * 100 : 0 }))} margin={{ top: 8, right: 10, bottom: 2, left: -12 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="asset" tickLine={false} axisLine={false} /><YAxis unit="%" tickLine={false} axisLine={false} /><Tooltip formatter={value => `${Number(value).toFixed(1)}%`} /><Bar dataKey="current" name="Current" fill="#2f766a" radius={[3, 3, 0, 0]} /><Bar dataKey="target" name="Target" fill="#d0a75e" radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer>
            <DataTable headers={['Asset class', 'Current weight', 'Target', 'Hard band']}>
              {comparisonRows.map(row => <tr key={row.asset_class}><td>{assetNames[row.asset_class] || row.asset_class}</td><td>{(Number(row.weight) * 100).toFixed(2)}%</td><td>{row.band ? `${(Number(row.band.target) * 100).toFixed(1)}%` : '—'}</td><td>{row.band ? `${(Number(row.band.lower) * 100).toFixed(1)}–${(Number(row.band.upper) * 100).toFixed(1)}%` : '—'}</td></tr>)}
            </DataTable>
          </> : <EmptyState title="Allocation unavailable" detail="No allocation data is recorded yet." />}
          <div className="band-caption">Targets and hard bands are read from the selected profile in validated backend policy data.</div>
        </Panel>
      </div>
      <Panel title="Holdings" eyebrow={`${bundle.client.holdings.length} positions`}>
        <DataTable headers={['Instrument', 'Quantity', 'Price', 'Market value', '% of NAV']}>
          {bundle.client.holdings.map(holding => <tr key={holding.instrument_id}><td><strong>{holding.instrument_id}</strong></td><td className="number-cell">{holding.quantity.toLocaleString('en-IN')}</td><td className="number-cell">{formatMoney(holding.price)}</td><td className="number-cell">{formatMoney(holding.market_value)}</td><td className="number-cell">{(Number(holding.nav_weight) * 100).toFixed(2)}%</td></tr>)}
        </DataTable>
      </Panel>
      <div className="two-column-panels">
        <Panel title="Cash-flow history" eyebrow={`${bundle.flows.length} recorded events`}>
          <DataTable headers={['Day', 'Direction', 'Requested', 'Applied', 'Unpaid']} empty="No cash flows recorded for this client.">
            {bundle.flows.map(flow => <tr key={flow.event_id}><td>D{flow.simulation_day} <small className="cell-subtitle">{flow.calendar_date}</small></td><td><StatusBadge value={flow.direction} /></td><td className="number-cell">{formatMoney(flow.requested)}</td><td className="number-cell">{formatMoney(flow.applied)}</td><td className="number-cell">{formatMoney(flow.unpaid)}</td></tr>)}
          </DataTable>
        </Panel>
        <Panel title="Trade history" eyebrow={`${bundle.trades.length} fills`}>
          <DataTable headers={['Day', 'Side', 'Instrument', 'Units', 'Gross', 'Fee']} empty="No executed trades recorded.">
            {bundle.trades.map(trade => <tr key={trade.order_id}><td>D{trade.simulation_day}</td><td><StatusBadge value={trade.side} /></td><td>{trade.instrument_id}</td><td className="number-cell">{trade.quantity.toLocaleString('en-IN')}</td><td className="number-cell">{formatMoney(trade.gross_notional)}</td><td className="number-cell">{formatMoney(trade.fee)}</td></tr>)}
          </DataTable>
        </Panel>
      </div>
      <Panel title="Breach and cure status" eyebrow={`${bundle.breaches.length} records`}>
        <DataTable headers={['Rule', 'Scope', 'Status', 'Detected', 'Cure deadline', 'Last observed', 'Incident']} empty="No breach records for this client.">
          {bundle.breaches.map(breach => <tr key={breach.breach_id}><td><strong>{breach.rule_id}</strong></td><td>{breach.scope_id}</td><td><StatusBadge value={breach.status} /></td><td>D{breach.first_detected_day}</td><td>D{breach.deadline_day}</td><td>{breach.observed_value} / {breach.limit_value}</td><td>{breach.incident_recorded ? <StatusBadge value="UNCURED" /> : '—'}</td></tr>)}
        </DataTable>
      </Panel>
    </>}
  </div>;
}

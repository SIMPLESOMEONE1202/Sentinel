import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from './App';
import { api } from './api';
import type { Audit, BreachList, ClientDetail, ClientRow, Decision, Policy, RunItem, RunSummary } from './types';

const run: RunItem = { run_id: 'run-test-001', scenario: 'baseline', seed: 77, status: 'completed', completed_days: 3, total_days: 3, error: null, created_at: '2027-01-04T00:00:00Z' };
const money = (paise: number) => ({ paise, inr: (paise / 100).toFixed(2) });
const client: ClientRow = { client_id: 'C-001', name: 'Client One', profile: 'P2', account_status: 'active', kyc_valid: true, profile_review_due_day: 250, nav: money(12500000), risk_zone: 'GREEN' };
const detail: ClientDetail = { ...client, cash: money(3000000), holdings: [{ instrument_id: 'INS-01', quantity: 100, price: money(95000), market_value: money(9500000), nav_weight: '0.76' }], excluded_sectors: [], excluded_issuers: [], excluded_instruments: [], open_breach_ids: [] };
const summary: RunSummary = { run_id: run.run_id, status: 'completed', scenario: 'baseline', seed: 77, completed_days: 3, total_days: 3, client_count: 1, final_nav: money(12500000), profile_distribution: { counts: { P2: 1 } }, risk_zones: { green: 1, amber: 0, red: 0 }, asset_allocation: { debt: money(9500000), cash_liquid: money(3000000) }, approved_decision_count: 2, executed_trade_count: 1, rejected_decision_count: 1, open_breach_count: 0, uncured_breach_count: 0 };
const trace = (rule_id: string, status: 'PASS' | 'FAIL' | 'NOT_APPLICABLE' = 'PASS') => ({ rule_id, status, observed_value: '0.25', limit: '0.50', explanation: `${rule_id} was checked.` });
const decision: Decision = { decision_id: 'decision-001', proposal_id: 'proposal-001', order_id: 'order-001', client_id: 'C-001', instrument_id: 'INS-01', side: 'BUY', quantity: 10, outcome: 'ACCEPTED', simulation_day: 1, portfolio_version: 2, rejection_explanations: [], rule_results: [trace('RULE-01'), trace('RULE-02')] };
const rejected: Decision = { ...decision, decision_id: 'decision-002', proposal_id: 'proposal-002', order_id: 'order-002', outcome: 'REJECTED', rule_results: [trace('RULE-01'), trace('RULE-02', 'FAIL')], rejection_explanations: ['Order exceeded configured limit.'] };
const breachList: BreachList = { items: [], incidents: [] };
const audit: Audit = { run_id: run.run_id, integrity: { valid: true, first_invalid_sequence: null, first_invalid_event_id: null, event_count: 125, explanation: 'event chain is intact' }, independent_audit: { passed: true, findings: [], fee_total_paise: 0, fill_count: 1 }, run_status: 'completed', completed_days: 3, total_days: 3, limitations: [], chain_head: 'a'.repeat(64) };
const policy: Policy = { global_policy: {}, profiles: { P2: { profile_id: 'P2', equity: { target: '0.20', lower: '0.10', upper: '0.30' }, debt: { target: '0.62', lower: '0.45', upper: '0.78' }, gold: { target: '0.06', lower: '0', upper: '0.10' }, cash_liquid: { target: '0.12', lower: '0.03', upper: '0.25' } } } };

function setupApi() {
  vi.spyOn(api, 'runs').mockResolvedValue({ items: [run] });
  vi.spyOn(api, 'summary').mockResolvedValue(summary);
  vi.spyOn(api, 'clients').mockResolvedValue({ items: [client] });
  vi.spyOn(api, 'breaches').mockResolvedValue(breachList);
  vi.spyOn(api, 'audit').mockResolvedValue(audit);
  vi.spyOn(api, 'decisions').mockResolvedValue({ items: [decision, rejected] });
  vi.spyOn(api, 'client').mockResolvedValue(detail);
  vi.spyOn(api, 'nav').mockResolvedValue({ points: [{ day: 0, calendar_date: '2027-01-04', nav: money(12000000) }, { day: 1, calendar_date: '2027-01-05', nav: money(12500000) }] });
  vi.spyOn(api, 'allocation').mockResolvedValue({ client_id: client.client_id, day: 2, nav: client.nav!, allocation: [{ asset_class: 'debt', value: money(9500000), weight: '0.76' }, { asset_class: 'cash_liquid', value: money(3000000), weight: '0.24' }], holdings: detail.holdings });
  vi.spyOn(api, 'cashFlows').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'trades').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'policy').mockResolvedValue(policy);
}

beforeEach(() => {
  window.history.pushState({}, '', '/');
  setupApi();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('Sentinel dashboard', () => {
  it('renders navigation and portfolio overview from API results', async () => {
    render(<App />);
    expect((await screen.findAllByText('₹1,25,000.00')).length).toBeGreaterThan(0);
    expect(screen.getByText('Approved proposals')).toBeInTheDocument();
    expect(screen.getByText('C-001')).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Main navigation' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /Portfolio Overview|Client Details|Compliance Decision Explorer|Simulation Control Room|Audit and Integrity/ })).toHaveLength(5);
  });

  it('selects a client from the overview and loads the matching detail', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByRole('row', { name: /C-001/ }));
    expect(await screen.findByRole('heading', { name: 'Client Details' })).toBeInTheDocument();
    expect((await screen.findAllByText('Holdings')).length).toBeGreaterThan(0);
    expect(api.client).toHaveBeenCalledWith(run.run_id, 'C-001');
    expect(screen.getByText(/Cash-flow history/)).toBeInTheDocument();
  });

  it('filters decisions by outcome and renders the selected rule trace', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByRole('button', { name: /Compliance Decision Explorer/ }));
    expect(await screen.findByText('decision-001')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Filter outcome'), 'REJECTED');
    expect(screen.queryByText('decision-001')).not.toBeInTheDocument();
    await user.click(screen.getByText('decision-002'));
    expect(screen.getByText('Order exceeded configured limit.')).toBeInTheDocument();
    expect((screen.getAllByText('RULE-02')).length).toBeGreaterThan(0);
    expect(screen.getByText('Order exceeded configured limit.')?.closest('.panel')).toBeTruthy();
  });

  it('validates the simulation seed and polls a started run to completion', async () => {
    const user = userEvent.setup();
    vi.spyOn(api, 'startRun').mockResolvedValue({ ...run, status: 'queued', completed_days: 0, total_days: 504 });
    vi.spyOn(api, 'progress').mockResolvedValue({ run_id: run.run_id, status: 'completed', completed_days: 504, total_days: 504, progress_ratio: '1.0000', error: null });
    render(<App />);
    await user.click(await screen.findByRole('button', { name: /Simulation Control Room/ }));
    await user.clear(screen.getByLabelText('Simulation seed'));
    await user.type(screen.getByLabelText('Simulation seed'), '999999999999');
    await user.click(screen.getByRole('button', { name: 'Start simulation' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a whole number');
    expect(api.startRun).not.toHaveBeenCalled();
    await user.clear(screen.getByLabelText('Simulation seed'));
    await user.type(screen.getByLabelText('Simulation seed'), '99');
    await user.click(screen.getByRole('button', { name: 'Start simulation' }));
    await waitFor(() => expect(api.progress).toHaveBeenCalled());
    expect(await screen.findByRole('heading', { name: 'Portfolio Overview' })).toBeInTheDocument();
    expect(api.startRun).toHaveBeenCalledWith('baseline', 99, false);
  });

  it('runs audit verification and copy-only tamper interaction', async () => {
    const user = userEvent.setup();
    vi.spyOn(api, 'verifyAudit').mockResolvedValue(audit);
    vi.spyOn(api, 'tamperDemo').mockResolvedValue({ run_id: run.run_id, original_integrity_valid: true, tamper_detected: true, first_invalid_sequence: 1, first_invalid_event_id: 'run-test-001-EV-00000001', explanation: 'modified payload detected', original_unchanged: true });
    render(<App />);
    await user.click(await screen.findByRole('button', { name: /Audit and Integrity/ }));
    await user.click(await screen.findByRole('button', { name: 'Verify audit' }));
    expect(api.verifyAudit).toHaveBeenCalledWith(run.run_id);
    await user.click(screen.getByRole('button', { name: 'Run tamper demonstration' }));
    expect(await screen.findByText('modified payload detected')).toBeInTheDocument();
    expect(screen.getByText('Original chain unchanged:')).toBeInTheDocument();
  });

  it('defers full audit verification while a selected run is still active', async () => {
    vi.spyOn(api, 'runs').mockResolvedValue({ items: [{ ...run, status: 'running', completed_days: 1 }] });
    window.history.pushState({}, '', '/audit');
    render(<App />);
    expect(await screen.findByText('Audit pending')).toBeInTheDocument();
    expect(api.audit).not.toHaveBeenCalled();
  });

  it('shows explicit empty and API error states', async () => {
    vi.spyOn(api, 'runs').mockResolvedValue({ items: [] });
    render(<App />);
    expect(await screen.findByText('No simulation run selected')).toBeInTheDocument();
    expect(screen.getByText('Create a synthetic run to see portfolio, risk, and compliance data.')).toBeInTheDocument();
  });

  it('shows the connection loading state while runs are being fetched', async () => {
    let resolveRuns!: (result: { items: RunItem[] }) => void;
    vi.spyOn(api, 'runs').mockImplementation(() => new Promise(resolve => { resolveRuns = resolve; }));
    render(<App />);
    expect(screen.getByRole('status')).toHaveTextContent('Connecting to Sentinel API');
    resolveRuns({ items: [] });
    expect(await screen.findByText('No simulation run selected')).toBeInTheDocument();
  });

  it('shows a backend failure instead of fabricating dashboard values', async () => {
    vi.spyOn(api, 'runs').mockRejectedValue(new Error('Sentinel API is offline.'));
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Sentinel API is offline.');
  });
});

import type {
  Allocation, Audit, BreachList, CashFlow, ClientDetail, ClientRow, Decision,
  NavPoint, Policy, Progress, RunItem, RunSummary, Scenario, TamperResult, Trade,
} from './types';

const baseUrl = import.meta.env.VITE_API_BASE_URL ?? '';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers: { ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers },
    });
  } catch {
    throw new Error('Unable to reach Sentinel API. Confirm the backend is running and try again.');
  }
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json() as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch { /* The API may return a plain-text error. */ }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  runs: () => request<{ items: RunItem[] }>('/api/runs?limit=100'),
  startRun: (scenario: Scenario, seed: number, adversarial_mode: boolean) =>
    request<RunItem>('/api/runs', { method: 'POST', body: JSON.stringify({ scenario, seed, adversarial_mode }) }),
  run: (runId: string) => request<RunItem>(`/api/runs/${encodeURIComponent(runId)}`),
  progress: (runId: string) => request<Progress>(`/api/runs/${encodeURIComponent(runId)}/progress`),
  summary: (runId: string) => request<RunSummary>(`/api/runs/${encodeURIComponent(runId)}/summary`),
  clients: (runId: string) => request<{ items: ClientRow[] }>(`/api/runs/${encodeURIComponent(runId)}/clients?limit=100`),
  client: (runId: string, clientId: string) => request<ClientDetail>(`/api/runs/${encodeURIComponent(runId)}/clients/${encodeURIComponent(clientId)}`),
  nav: (runId: string, clientId: string) => request<{ points: NavPoint[] }>(`/api/runs/${encodeURIComponent(runId)}/clients/${encodeURIComponent(clientId)}/nav`),
  allocation: (runId: string, clientId: string) => request<Allocation>(`/api/runs/${encodeURIComponent(runId)}/clients/${encodeURIComponent(clientId)}/allocation`),
  cashFlows: (runId: string, clientId: string) => request<{ items: CashFlow[] }>(`/api/runs/${encodeURIComponent(runId)}/clients/${encodeURIComponent(clientId)}/cash-flows`),
  trades: (runId: string, clientId: string) => request<{ items: Trade[] }>(`/api/runs/${encodeURIComponent(runId)}/clients/${encodeURIComponent(clientId)}/trades?limit=100`),
  decisions: (runId: string) => request<{ items: Decision[] }>(`/api/runs/${encodeURIComponent(runId)}/decisions?limit=500`),
  decision: (runId: string, id: string) => request<Decision>(`/api/runs/${encodeURIComponent(runId)}/decisions/${encodeURIComponent(id)}`),
  breaches: (runId: string) => request<BreachList>(`/api/runs/${encodeURIComponent(runId)}/breaches`),
  audit: (runId: string) => request<Audit>(`/api/runs/${encodeURIComponent(runId)}/audit`),
  verifyAudit: (runId: string) => request<Audit>(`/api/runs/${encodeURIComponent(runId)}/audit/verify`, { method: 'POST' }),
  tamperDemo: (runId: string) => request<TamperResult>(`/api/runs/${encodeURIComponent(runId)}/audit/tamper-demo`, { method: 'POST' }),
  policy: () => request<Policy>('/api/policy'),
};

export function formatMoney(money: { inr: string } | null | undefined): string {
  return money ? `₹${Number(money.inr).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—';
}

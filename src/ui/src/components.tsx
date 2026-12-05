import type { PropsWithChildren, ReactNode } from 'react';

export function LoadingState({ label = 'Loading data…' }: { label?: string }) {
  return <div className="state-card" role="status"><span className="spinner" />{label}</div>;
}

export function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return <div className="state-card error-state" role="alert"><strong>Data unavailable</strong><span>{message}</span>{retry && <button className="button button-secondary" onClick={retry}>Try again</button>}</div>;
}

export function EmptyState({ title, detail, action }: { title: string; detail: string; action?: ReactNode }) {
  return <div className="empty-state"><strong>{title}</strong><p>{detail}</p>{action}</div>;
}

export function Panel({ title, eyebrow, action, children, className = '' }: PropsWithChildren<{ title: string; eyebrow?: string; action?: ReactNode; className?: string }>) {
  return <section className={`panel ${className}`}><div className="panel-heading"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h2>{title}</h2></div>{action}</div>{children}</section>;
}

export function Metric({ label, value, note, tone }: { label: string; value: ReactNode; note?: string; tone?: 'green' | 'amber' | 'red' }) {
  return <div className={`metric ${tone ? `metric-${tone}` : ''}`}><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</div>;
}

export function StatusBadge({ value }: { value: string | null | undefined }) {
  const label = value || 'UNASSESSED';
  const normalized = label.toLowerCase().replaceAll('_', '-');
  return <span className={`status-badge status-${normalized}`}>{label.replaceAll('_', ' ')}</span>;
}

export function DataTable({ headers, children, empty }: PropsWithChildren<{ headers: string[]; empty?: string }>) {
  const hasRows = Array.isArray(children) ? children.length > 0 : Boolean(children);
  return <div className="table-scroll"><table><thead><tr>{headers.map(header => <th key={header}>{header}</th>)}</tr></thead><tbody>{hasRows ? children : <tr><td className="table-empty" colSpan={headers.length}>{empty || 'No records available.'}</td></tr>}</tbody></table></div>;
}

export function SectionHeading({ title, detail, children }: PropsWithChildren<{ title: string; detail?: string }>) {
  return <div className="section-heading"><div><h1>{title}</h1>{detail && <p>{detail}</p>}</div>{children}</div>;
}

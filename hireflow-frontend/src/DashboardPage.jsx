import { useEffect, useState } from 'react';
import { api, getTokens } from './api';

async function downloadDashboardCsv() {
  const tokens = getTokens();
  const res = await fetch('/api/dashboard/export.csv', {
    headers: tokens?.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  if (!res.ok) throw new Error('Could not export CSV report.');
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'hireflow-applications-report.csv';
  a.click();
  URL.revokeObjectURL(url);
}

export default function DashboardPage() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    setErr('');
    try {
      setData(await api('dashboard/'));
    } catch (e) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading) return <p>Loading dashboard…</p>;
  if (err) return <div className="alert alert-danger">{err}</div>;
  if (!data) return null;

  const maxFunnel = Math.max(1, ...(data.funnel || []).map((f) => f.count));
  const monitor = data.automation_monitor;

  return (
    <>
      <div className="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
        <div>
          <h2 className="mb-0">Dashboards &amp; reports</h2>
          <small className="text-secondary">Scope: {data.scope === 'all' ? 'All organization data (Admin)' : 'Your jobs only (Recruiter)'}</small>
        </div>
        <div className="d-flex gap-2">
          <button type="button" className="btn btn-outline-secondary btn-sm" onClick={load}>Refresh</button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => downloadDashboardCsv().catch((e) => setErr(e.message))}
          >
            Export CSV
          </button>
        </div>
      </div>

      <div className="row g-3 mb-3">
        <div className="col-6 col-md-3">
          <div className="sheet mb-0 p-3 text-center">
            <div className="text-secondary small">Total jobs</div>
            <div className="fs-3 fw-bold">{data.totals.jobs}</div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="sheet mb-0 p-3 text-center">
            <div className="text-secondary small">Applications</div>
            <div className="fs-3 fw-bold">{data.totals.applications}</div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="sheet mb-0 p-3 text-center">
            <div className="text-secondary small">Hired</div>
            <div className="fs-3 fw-bold">{data.time_to_hire.hired_count}</div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="sheet mb-0 p-3 text-center">
            <div className="text-secondary small">Avg time-to-hire</div>
            <div className="fs-3 fw-bold">
              {data.time_to_hire.avg_days !== null ? `${data.time_to_hire.avg_days}d` : '—'}
            </div>
          </div>
        </div>
      </div>

      <section className="sheet">
        <h3 className="h5 mb-3">Hiring funnel</h3>
        {data.funnel.map((row) => (
          <div key={row.status} className="mb-2">
            <div className="d-flex justify-content-between small mb-1">
              <span>{row.status}</span>
              <strong>{row.count}</strong>
            </div>
            <div className="progress" style={{ height: '10px' }}>
              <div
                className={`progress-bar ${row.status === 'HIRED' ? 'bg-success' : row.status === 'REJECTED' || row.status === 'WITHDRAWN' ? 'bg-secondary' : 'bg-primary'}`}
                style={{ width: `${Math.round((row.count / maxFunnel) * 100)}%` }}
              />
            </div>
          </div>
        ))}
      </section>

      <div className="row g-3 mb-3">
        <div className="col-lg-7">
          <section className="sheet mb-0 h-100">
            <h3 className="h5">Applications per job</h3>
            <div className="table-responsive">
              <table className="table table-sm mb-0">
                <thead><tr><th>Job</th><th>Status</th><th className="text-end">Applications</th></tr></thead>
                <tbody>
                  {data.applications_per_job.map((j) => (
                    <tr key={j.job_id}>
                      <td>{j.title}</td>
                      <td><span className="badge text-bg-light border text-dark">{j.status}</span></td>
                      <td className="text-end fw-semibold">{j.applications}</td>
                    </tr>
                  ))}
                  {!data.applications_per_job.length && (
                    <tr><td colSpan={3} className="text-secondary">No jobs yet.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>

        <div className="col-lg-5">
          <section className="sheet mb-0 h-100">
            <h3 className="h5">Source analytics</h3>
            <div className="small fw-semibold text-secondary mb-1">Applications by source</div>
            <ul className="list-group list-group-flush mb-3">
              {data.source_analytics.applications.map((s) => (
                <li key={`a-${s.source}`} className="list-group-item d-flex justify-content-between px-0 py-1">
                  <span>{s.source}</span><strong>{s.count}</strong>
                </li>
              ))}
              {!data.source_analytics.applications.length && <li className="list-group-item px-0 text-secondary">No data</li>}
            </ul>
            {data.source_analytics.candidates?.length > 0 && (
              <>
                <div className="small fw-semibold text-secondary mb-1">Candidates by intake source</div>
                <ul className="list-group list-group-flush">
                  {data.source_analytics.candidates.map((s) => (
                    <li key={`c-${s.source}`} className="list-group-item d-flex justify-content-between px-0 py-1">
                      <span>{s.source}</span><strong>{s.count}</strong>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>
      </div>

      {monitor && (
        <section className="sheet">
          <h3 className="h5">Automation monitor</h3>
          <div className="row g-3 mb-3">
            {monitor.task_totals && (
              <div className="col-md-4">
                <div className="border rounded p-2 bg-light small">
                  <div className="fw-semibold mb-1">Task runs</div>
                  <div>Success: <strong>{monitor.task_totals.SUCCESS}</strong></div>
                  <div>Failed: <strong className="text-danger">{monitor.task_totals.FAILED}</strong></div>
                  <div>Skipped: <strong>{monitor.task_totals.SKIPPED}</strong></div>
                </div>
              </div>
            )}
            <div className="col-md-4">
              <div className="border rounded p-2 bg-light small">
                <div className="fw-semibold mb-1">Email queue</div>
                <div>Queued: <strong>{monitor.email_queue.QUEUED}</strong></div>
                <div>Sent: <strong className="text-success">{monitor.email_queue.SENT}</strong></div>
                <div>Failed: <strong className="text-danger">{monitor.email_queue.FAILED}</strong></div>
              </div>
            </div>
            {monitor.webhooks && (
              <div className="col-md-4">
                <div className="border rounded p-2 bg-light small">
                  <div className="fw-semibold mb-1">Webhook deliveries</div>
                  <div>Delivered: <strong className="text-success">{monitor.webhooks.DELIVERED}</strong></div>
                  <div>Retrying: <strong>{monitor.webhooks.RETRYING}</strong> (retried rows: {monitor.webhooks.retried_count})</div>
                  <div>Failed: <strong className="text-danger">{monitor.webhooks.FAILED}</strong></div>
                </div>
              </div>
            )}
          </div>

          {monitor.recent_logs?.length > 0 && (
            <div className="table-responsive">
              <table className="table table-sm mb-0 small">
                <thead><tr><th>Task</th><th>Status</th><th>Duration</th><th>Summary</th></tr></thead>
                <tbody>
                  {monitor.recent_logs.map((l) => (
                    <tr key={l.id}>
                      <td><code>{l.task_name}</code></td>
                      <td>
                        <span className={`badge ${l.status === 'SUCCESS' ? 'text-bg-success' : l.status === 'FAILED' ? 'text-bg-danger' : 'text-bg-secondary'}`}>
                          {l.status}
                        </span>
                      </td>
                      <td>{l.duration_ms} ms</td>
                      <td>{l.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}

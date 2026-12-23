import { useEffect, useState } from 'react';
import { api } from './api';
import { useStore } from './store';

const DRAFT_TYPES = [
  { value: 'ACKNOWLEDGEMENT', label: 'Acknowledgement email', target: 'application' },
  { value: 'SHORTLIST', label: 'Shortlist email', target: 'application' },
  { value: 'REJECTION', label: 'Rejection email', target: 'application' },
  { value: 'INTERVIEW_INVITE', label: 'Interview invite email', target: 'application' },
  { value: 'JOB_DESCRIPTION', label: 'Job description', target: 'job' },
  { value: 'FEEDBACK_SUMMARY', label: 'Feedback summary', target: 'application' },
];

const EMAIL_TYPES = new Set(['ACKNOWLEDGEMENT', 'SHORTLIST', 'REJECTION', 'INTERVIEW_INVITE']);

function DraftEditor({ item, onSave, onCancel }) {
  const isEmail = EMAIL_TYPES.has(item.output_type);
  const c = item.content_json || {};
  const [subject, setSubject] = useState(c.subject || '');
  const [body, setBody] = useState(c.body || '');
  const [title, setTitle] = useState(c.title || '');
  const [description, setDescription] = useState(c.description || '');
  const [summary, setSummary] = useState(c.summary || '');
  const [strengths, setStrengths] = useState((c.strengths || []).join('\n'));
  const [concerns, setConcerns] = useState((c.concerns || []).join('\n'));
  const [err, setErr] = useState('');

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    let content_json = {};
    if (isEmail) {
      content_json = { subject, body };
    } else if (item.output_type === 'JOB_DESCRIPTION') {
      content_json = { title, description };
    } else {
      content_json = {
        summary,
        strengths: strengths.split('\n').map((s) => s.trim()).filter(Boolean),
        concerns: concerns.split('\n').map((s) => s.trim()).filter(Boolean),
      };
    }
    try {
      await onSave(item.id, content_json);
    } catch (error) {
      setErr(error.message);
    }
  };

  return (
    <form onSubmit={submit} className="border rounded p-3 mt-2 bg-light">
      {isEmail && (
        <>
          <label className="form-label d-block mb-2">Subject
            <input className="form-control form-control-sm mt-1" required value={subject} onChange={(e) => setSubject(e.target.value)} />
          </label>
          <label className="form-label d-block mb-2">Body
            <textarea className="form-control form-control-sm mt-1" rows="5" required value={body} onChange={(e) => setBody(e.target.value)} />
          </label>
        </>
      )}
      {item.output_type === 'JOB_DESCRIPTION' && (
        <>
          <label className="form-label d-block mb-2">Title
            <input className="form-control form-control-sm mt-1" required value={title} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="form-label d-block mb-2">Description
            <textarea className="form-control form-control-sm mt-1" rows="5" required value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
        </>
      )}
      {item.output_type === 'FEEDBACK_SUMMARY' && (
        <>
          <label className="form-label d-block mb-2">Summary
            <textarea className="form-control form-control-sm mt-1" rows="3" required value={summary} onChange={(e) => setSummary(e.target.value)} />
          </label>
          <label className="form-label d-block mb-2">Strengths (one per line)
            <textarea className="form-control form-control-sm mt-1" rows="2" value={strengths} onChange={(e) => setStrengths(e.target.value)} />
          </label>
          <label className="form-label d-block mb-2">Concerns (one per line)
            <textarea className="form-control form-control-sm mt-1" rows="2" value={concerns} onChange={(e) => setConcerns(e.target.value)} />
          </label>
        </>
      )}
      {err && <div className="alert alert-danger py-1 px-2 small">{err}</div>}
      <button className="btn btn-primary btn-sm me-2">Save draft</button>
      <button type="button" className="btn btn-outline-secondary btn-sm" onClick={onCancel}>Cancel</button>
    </form>
  );
}

export default function ApprovalsPage() {
  const { jobs, applications } = useStore();
  const [drafts, setDrafts] = useState([]);
  const [emails, setEmails] = useState([]);
  const [filter, setFilter] = useState('DRAFT');
  const [outputType, setOutputType] = useState('ACKNOWLEDGEMENT');
  const [applicationId, setApplicationId] = useState('');
  const [jobId, setJobId] = useState('');
  const [editingId, setEditingId] = useState(null);
  const [note, setNote] = useState(null);

  const selectedMeta = DRAFT_TYPES.find((t) => t.value === outputType);

  const load = async (statusFilter = filter) => {
    try {
      const qs = statusFilter && statusFilter !== 'ALL' ? `?status=${statusFilter}` : '';
      const [d, q] = await Promise.all([api(`ai-outputs/${qs}`), api('email-queue/')]);
      setDrafts(d);
      setEmails(q);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  useEffect(() => { load(filter); }, [filter]);

  const generate = async (e) => {
    e.preventDefault();
    setNote(null);
    try {
      const payload = selectedMeta.target === 'job'
        ? { output_type: outputType, jobId }
        : { output_type: outputType, applicationId };
      await api('ai-outputs/', 'POST', payload);
      setNote(['success', 'Saved as DRAFT. Nothing is sent until you approve it.']);
      await load(filter);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  const saveEdit = async (id, content_json) => {
    await api(`ai-outputs/${id}/`, 'PATCH', { content_json });
    setEditingId(null);
    setNote(['success', 'Draft updated.']);
    await load(filter);
  };

  const decide = async (id, action) => {
    setNote(null);
    try {
      await api(`ai-outputs/${id}/${action}/`, 'POST');
      setNote([
        'success',
        action === 'approve'
          ? 'Approved. Email drafts are queued for sending (console email backend in dev).'
          : 'Draft rejected and will never be sent.',
      ]);
      await load(filter);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <form onSubmit={generate} className="sheet">
        <h2>AI Approval Center</h2>
        <p className="text-secondary">
          AI generates <strong>DRAFT</strong> content only. Nothing enters the email queue until a human approves it.
        </p>
        <div className="row g-2 align-items-end">
          <div className="col-md-4">
            <label className="form-label small d-block mb-0">Draft type
              <select className="form-select mt-1" value={outputType} onChange={(e) => setOutputType(e.target.value)}>
                {DRAFT_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
            </label>
          </div>
          <div className="col-md-5">
            {selectedMeta.target === 'job' ? (
              <label className="form-label small d-block mb-0">Job
                <select className="form-select mt-1" required value={jobId} onChange={(e) => setJobId(e.target.value)}>
                  <option value="">Choose a job</option>
                  {jobs.map((j) => <option key={j.id} value={j.id}>{j.title}</option>)}
                </select>
              </label>
            ) : (
              <label className="form-label small d-block mb-0">Application
                <select className="form-select mt-1" required value={applicationId} onChange={(e) => setApplicationId(e.target.value)}>
                  <option value="">Choose an application</option>
                  {applications.map((a) => (
                    <option key={a.id} value={a.id}>{a.name} — {a.jobTitle} ({a.status})</option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <div className="col-md-3">
            <button className="btn btn-primary w-100">Generate draft</button>
          </div>
        </div>
        {note && <div className={`alert alert-${note[0]} mt-3 mb-0`}>{note[1]}</div>}
      </form>

      <div className="d-flex justify-content-between align-items-center mb-2">
        <h3 className="h5 mb-0">AI outputs ({drafts.length})</h3>
        <select className="form-select w-auto" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="DRAFT">Drafts</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
          <option value="ALL">All</option>
        </select>
      </div>

      {!drafts.length && <p className="sheet">No drafts in this view.</p>}
      {drafts.map((d) => {
        const c = d.content_json || {};
        return (
          <article key={d.id} className="sheet">
            <header className="d-flex justify-content-between flex-wrap gap-2 mb-2">
              <div>
                <span className="badge text-bg-dark me-2">{d.output_type}</span>
                <span className={`badge ${d.status === 'APPROVED' ? 'text-bg-success' : d.status === 'REJECTED' ? 'text-bg-danger' : 'text-bg-warning'}`}>
                  {d.status}
                </span>
                <span className="ms-2 small text-secondary">
                  {d.candidateName ? `${d.candidateName} · ` : ''}{d.jobTitle || ''}
                </span>
              </div>
              {d.approved_by_email && (
                <small className="text-secondary">
                  Reviewed by {d.approved_by_email}
                  {d.approved_at ? ` at ${new Date(d.approved_at).toLocaleString()}` : ''}
                </small>
              )}
            </header>

            {EMAIL_TYPES.has(d.output_type) && (
              <div className="small">
                <div><strong>To:</strong> {c.to_email}</div>
                <div><strong>Subject:</strong> {c.subject}</div>
                <pre className="bg-light p-2 rounded mt-1 mb-2" style={{ whiteSpace: 'pre-wrap' }}>{c.body}</pre>
              </div>
            )}
            {d.output_type === 'JOB_DESCRIPTION' && (
              <div className="small">
                <div><strong>Title:</strong> {c.title}</div>
                <pre className="bg-light p-2 rounded mt-1 mb-2" style={{ whiteSpace: 'pre-wrap' }}>{c.description}</pre>
              </div>
            )}
            {d.output_type === 'FEEDBACK_SUMMARY' && (
              <div className="small">
                <p className="mb-1">{c.summary}</p>
                {c.strengths?.length > 0 && <div className="mb-1"><strong>Strengths:</strong> {c.strengths.join(', ')}</div>}
                {c.concerns?.length > 0 && <div className="mb-1"><strong>Concerns:</strong> {c.concerns.join(', ')}</div>}
              </div>
            )}

            {d.status === 'DRAFT' && (
              <div className="d-flex flex-wrap gap-2 mt-2">
                <button className="btn btn-sm btn-outline-secondary" onClick={() => setEditingId(editingId === d.id ? null : d.id)}>
                  {editingId === d.id ? 'Close editor' : 'Edit'}
                </button>
                <button className="btn btn-sm btn-success" onClick={() => decide(d.id, 'approve')}>Approve</button>
                <button className="btn btn-sm btn-outline-danger" onClick={() => decide(d.id, 'reject')}>Reject</button>
              </div>
            )}

            {editingId === d.id && (
              <DraftEditor item={d} onSave={saveEdit} onCancel={() => setEditingId(null)} />
            )}
          </article>
        );
      })}

      <section className="sheet">
        <h3 className="h5">Email queue ({emails.length})</h3>
        {!emails.length ? <p className="mb-0 text-secondary">No approved emails queued yet.</p> : (
          <div className="table-responsive">
            <table className="table table-sm mb-0">
              <thead><tr><th>Type</th><th>To</th><th>Subject</th><th>Status</th><th>Attempts</th></tr></thead>
              <tbody>
                {emails.map((e) => (
                  <tr key={e.id}>
                    <td>{e.outputType || '—'}</td>
                    <td>{e.recipient_email}</td>
                    <td>{e.subject}</td>
                    <td>
                      <span className={`badge ${e.status === 'SENT' ? 'text-bg-success' : e.status === 'FAILED' ? 'text-bg-danger' : 'text-bg-warning'}`}>
                        {e.status}
                      </span>
                    </td>
                    <td>{e.attempts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

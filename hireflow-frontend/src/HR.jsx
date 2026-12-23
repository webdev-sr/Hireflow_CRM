import { useState } from 'react';
import { getTokens } from './api';
import { useStore } from './store';

async function downloadResume(resumeId, filename) {
  const tokens = getTokens();
  const res = await fetch(`/api/resumes/${resumeId}/download/`, {
    headers: tokens?.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  if (!res.ok) throw new Error('Could not download resume file.');
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || 'resume';
  a.click();
  URL.revokeObjectURL(url);
}

function ParsedEditor({ application, onSave, onCancel }) {
  const p = application.parsed || {};
  const [skills, setSkills] = useState((p.skills || []).join(', '));
  const [education, setEducation] = useState((p.education || []).join('\n'));
  const [experience, setExperience] = useState((p.experience || []).join('\n'));
  const [summary, setSummary] = useState(p.summary || '');
  const [err, setErr] = useState('');
  const [saving, setSaving] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    setSaving(true);
    try {
      await onSave(application.id, {
        skills: skills.split(',').map((s) => s.trim()).filter(Boolean),
        education: education.split('\n').map((s) => s.trim()).filter(Boolean),
        experience: experience.split('\n').map((s) => s.trim()).filter(Boolean),
        summary: summary.trim(),
      });
    } catch (error) {
      setErr(error.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="border rounded p-3 mt-2 bg-light">
      <h4 className="h6">Manual correction (saved as parsed data)</h4>
      <label className="form-label d-block mb-2">Skills (comma separated)
        <input className="form-control form-control-sm mt-1" value={skills} onChange={(e) => setSkills(e.target.value)} />
      </label>
      <label className="form-label d-block mb-2">Education (one per line)
        <textarea className="form-control form-control-sm mt-1" rows="2" value={education} onChange={(e) => setEducation(e.target.value)} />
      </label>
      <label className="form-label d-block mb-2">Experience (one per line)
        <textarea className="form-control form-control-sm mt-1" rows="3" value={experience} onChange={(e) => setExperience(e.target.value)} />
      </label>
      <label className="form-label d-block mb-2">Summary
        <textarea className="form-control form-control-sm mt-1" rows="2" maxLength={800} value={summary} onChange={(e) => setSummary(e.target.value)} />
      </label>
      {err && <div className="alert alert-danger py-1 px-2 small">{err}</div>}
      <button className="btn btn-primary btn-sm me-2" disabled={saving}>{saving ? 'Saving…' : 'Save correction'}</button>
      <button type="button" className="btn btn-outline-secondary btn-sm" onClick={onCancel}>Cancel</button>
    </form>
  );
}

function ParseBadge({ status }) {
  if (status === 'PENDING') {
    return (
      <span className="badge text-bg-warning">
        <span className="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true" />
        PENDING
      </span>
    );
  }
  if (status === 'OK') return <span className="badge text-bg-success">OK</span>;
  return <span className="badge text-bg-danger">FAILED</span>;
}

export default function HR() {
  const { jobs, applications, setStatus, updateParsed, reparseApplication, rematchApplication } = useStore();
  const [jobId, setJobId] = useState('');
  const [editingId, setEditingId] = useState(null);
  const [actionErr, setActionErr] = useState('');

  const job = jobs.find((j) => j.id === jobId) || jobs[0];
  if (!job) return <p>No jobs yet. Post a job to start reviewing.</p>;

  const ranked = applications
    .filter((a) => a.jobId === job.id)
    .sort((a, b) => (b.match_result?.score ?? -1) - (a.match_result?.score ?? -1));
  const shortlisted = ranked.filter((a) => a.status === 'SHORTLISTED');

  const handleSaveParsed = async (id, payload) => {
    await updateParsed(id, payload);
    setEditingId(null);
  };

  const handleAction = async (fn, id) => {
    setActionErr('');
    try {
      await fn(id);
    } catch (e) {
      setActionErr(e.message);
    }
  };

  return (
    <>
      <h2>HR review</h2>
      <select className="form-select mb-3" aria-label="Job" value={job.id} onChange={(e) => setJobId(e.target.value)}>
        {jobs.map((j) => <option key={j.id} value={j.id}>{j.title}</option>)}
      </select>
      {actionErr && <div className="alert alert-danger">{actionErr}</div>}
      <p><strong>Shortlisted ({shortlisted.length}):</strong> {shortlisted.map((a) => a.name).join(', ') || 'none yet'}</p>
      {!ranked.length && <p>No applications for this job yet.</p>}

      {ranked.map((a) => {
        const mr = a.match_result;
        const score = mr ? Math.round(mr.score) : null;
        return (
          <article key={a.id} className="sheet candidate">
            <header className="d-flex justify-content-between gap-3 flex-wrap">
              <div>
                <h3>{a.name}</h3>
                <div className="text-secondary">{a.email} {a.phone}</div>
              </div>
              <div className="text-end">
                <div className="score">{score !== null ? `${score}%` : '—'}</div>
                <div className="d-flex justify-content-end gap-1 flex-wrap">
                  {mr?.recommended && <span className="badge text-bg-success">Recommended</span>}
                  {mr?.algorithm_version && (
                    <span className="badge text-bg-light border text-dark">{mr.algorithm_version}</span>
                  )}
                </div>
              </div>
            </header>

            <div className="mt-2 d-flex align-items-center flex-wrap gap-2">
              <strong className="small">AI parse status:</strong>
              <ParseBadge status={a.parse_status} />
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm py-0"
                onClick={() => setEditingId(editingId === a.id ? null : a.id)}
              >
                {editingId === a.id ? 'Close editor' : 'Edit parsed data'}
              </button>
              <button
                type="button"
                className="btn btn-outline-primary btn-sm py-0"
                disabled={a.parse_status === 'PENDING'}
                onClick={() => handleAction(reparseApplication, a.id)}
              >
                Retry AI parse
              </button>
              <button
                type="button"
                className="btn btn-outline-dark btn-sm py-0"
                onClick={() => handleAction(rematchApplication, a.id)}
              >
                Recalculate match
              </button>
            </div>

            {a.parse_status === 'PENDING' && (
              <p className="mt-2 text-secondary mb-2">AI is reading this resume in the background. This page updates automatically.</p>
            )}
            {a.parse_status === 'OK' && a.parsed && (
              <div className="mt-2 mb-2">
                <p className="mb-1"><strong>AI summary (check before relying on it):</strong> {a.parsed.summary || '—'}</p>
                {a.parsed.skills?.length > 0 && <p className="mb-1 small"><strong>Skills:</strong> {a.parsed.skills.join(', ')}</p>}
                {a.parsed.education?.length > 0 && <p className="mb-1 small"><strong>Education:</strong> {a.parsed.education.join(' · ')}</p>}
                {a.parsed.experience?.length > 0 && <p className="mb-1 small"><strong>Experience:</strong> {a.parsed.experience.join(' · ')}</p>}
              </div>
            )}
            {a.parse_status === 'FAILED' && (
              <p className="mt-2 text-danger mb-2">AI reading failed. Review the resume manually, retry parsing, or enter parsed details.</p>
            )}

            {editingId === a.id && (
              <ParsedEditor
                application={a}
                onSave={handleSaveParsed}
                onCancel={() => setEditingId(null)}
              />
            )}

            {mr ? (
              <div className="table-responsive mt-2">
                <table className="table ledger">
                  <thead><tr><th>Skill</th><th>Type</th><th>Weight</th><th>Result</th><th>Source</th><th>Evidence</th></tr></thead>
                  <tbody>
                    {(mr.rows || []).map((r) => (
                      <tr key={r.skill} className={r.matched ? 'hit' : 'miss'}>
                        <td>{r.skill}</td>
                        <td>{r.type}</td>
                        <td>{r.weight}</td>
                        <td>{r.matched ? '✓ Matched' : '✗ Missing'}</td>
                        <td className="small text-secondary">{r.source || '—'}</td>
                        <td>{r.evidence || 'No mention'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="mt-2 text-secondary small">No match snapshot yet. Click <strong>Recalculate match</strong> to compute it now.</p>
            )}

            <button className="btn btn-primary btn-sm me-2" disabled={a.status === 'SHORTLISTED'}
              onClick={() => setStatus(a.id, 'SHORTLISTED')}>
              {a.status === 'SHORTLISTED' ? 'Shortlisted' : 'Shortlist'}
            </button>
            {a.status === 'SHORTLISTED' && (
              <button className="btn btn-outline-secondary btn-sm me-2" onClick={() => setStatus(a.id, 'UNDER_REVIEW')}>Remove</button>
            )}
            {a.resumeId && (
              <button
                className="btn btn-outline-primary btn-sm"
                onClick={() => downloadResume(a.resumeId, a.resumeFilename)}
              >
                Download resume
              </button>
            )}
          </article>
        );
      })}
    </>
  );
}

import { useEffect, useState } from 'react';
import { api } from './api';
import { useStore } from './store';

export function CandidateProfile() {
  const { reload } = useStore();
  const [profile, setProfile] = useState(null);
  const [f, setF] = useState({ full_name: '', phone: '', location: '', skills: '', marketing_opt_in: false });
  const [note, setNote] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api('candidate/profile/')
      .then((data) => {
        setProfile(data);
        setF({
          full_name: data.full_name || '',
          phone: data.phone || '',
          location: data.location || '',
          skills: (data.skills || []).join(', '),
          marketing_opt_in: Boolean(data.marketing_opt_in),
        });
      })
      .catch((err) => setNote(['danger', err.message]))
      .finally(() => setLoading(false));
  }, []);

  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    setNote(null);
    try {
      const updated = await api('candidate/profile/', 'PATCH', {
        full_name: f.full_name,
        phone: f.phone,
        location: f.location,
        skills: f.skills,
        marketing_opt_in: f.marketing_opt_in,
      });
      setProfile(updated);
      setF({
        full_name: updated.full_name || '',
        phone: updated.phone || '',
        location: updated.location || '',
        skills: (updated.skills || []).join(', '),
        marketing_opt_in: Boolean(updated.marketing_opt_in),
      });
      await reload();
      setNote(['success', 'Profile saved and normalized.']);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  if (loading) return <p>Loading profile…</p>;
  return (
    <form onSubmit={submit} className="sheet">
      <h2>My profile</h2>
      <p className="text-secondary">Phone numbers default to India (+91). Skills are normalized using standard aliases.</p>
      <label className="form-label d-block mb-3">Account email
        <input className="form-control mt-1" value={profile?.email || ''} readOnly disabled />
      </label>
      <label className="form-label d-block mb-3">Full name
        <input className="form-control mt-1" value={f.full_name} onChange={set('full_name')} />
      </label>
      <label className="form-label d-block mb-3">Phone
        <input className="form-control mt-1" placeholder="9876543210 or +919876543210" value={f.phone} onChange={set('phone')} />
        {profile?.normalized_phone && (
          <div className="form-text">Normalized: <code>{profile.normalized_phone}</code></div>
        )}
      </label>
      <label className="form-label d-block mb-3">Location
        <input className="form-control mt-1" placeholder="Chennai, Bengaluru" value={f.location} onChange={set('location')} />
      </label>
      <label className="form-label d-block mb-3">Skills (comma separated)
        <input className="form-control mt-1" placeholder="JS, ReactJS, DRF, Postgres" value={f.skills} onChange={set('skills')} />
      </label>
      {profile?.skills?.length > 0 && (
        <div className="mb-3 d-flex flex-wrap gap-1">
          {profile.skills.map((s) => <span key={s} className="badge text-bg-light border text-dark">{s}</span>)}
        </div>
      )}
      <div className="form-check mb-3">
        <input
          id="marketing-opt-in"
          className="form-check-input"
          type="checkbox"
          checked={f.marketing_opt_in}
          onChange={set('marketing_opt_in')}
        />
        <label className="form-check-label" htmlFor="marketing-opt-in">
          Receive job-alert campaigns (you can opt out at any time)
        </label>
      </div>
      {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
      <button className="btn btn-primary">Save profile</button>
    </form>
  );
}

export function CsvIntake() {
  const [file, setFile] = useState(null);
  const [report, setReport] = useState(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (!file) return setErr('Select a CSV file.');
    setErr('');
    setReport(null);
    setBusy(true);
    try {
      const formData = new FormData();
      formData.append('file', file);
      const data = await api('intake/csv/', 'POST', formData);
      setReport(data);
    } catch (error) {
      setErr(error.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <form onSubmit={submit} className="sheet">
        <h2>Import candidates (CSV)</h2>
        <p className="text-secondary">
          Columns: <code>email</code> (required), <code>name</code> or <code>full_name</code>, <code>phone</code>, <code>location</code>, <code>skills</code>.
          Each row is validated separately — one bad row will not fail the file.
        </p>
        <input
          type="file"
          accept=".csv,text/csv"
          className="form-control mb-3"
          onChange={(e) => setFile(e.target.files[0] || null)}
        />
        {err && <div className="alert alert-danger">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Importing…' : 'Upload CSV'}</button>
      </form>

      {report && (
        <section className="sheet">
          <h3>Import report</h3>
          <div className="d-flex flex-wrap gap-3 mb-3">
            <span><strong>Total rows:</strong> {report.total_rows}</span>
            <span className="text-success"><strong>Created:</strong> {report.created_count}</span>
            <span className="text-danger"><strong>Failed / skipped:</strong> {report.failed_count}</span>
            <span className="text-warning"><strong>Duplicates flagged:</strong> {report.duplicate_flags_created}</span>
          </div>
          {report.errors?.length > 0 && (
            <div className="table-responsive">
              <table className="table table-sm">
                <thead><tr><th>Row</th><th>Email</th><th>Reason</th></tr></thead>
                <tbody>
                  {report.errors.map((e, i) => (
                    <tr key={`${e.row}-${i}`}><td>{e.row}</td><td>{e.email || '—'}</td><td>{e.error}</td></tr>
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

export function AdminDuplicates() {
  const [items, setItems] = useState([]);
  const [filter, setFilter] = useState('PENDING');
  const [note, setNote] = useState(null);
  const [loading, setLoading] = useState(true);

  const load = async (statusFilter) => {
    setLoading(true);
    try {
      const qs = statusFilter && statusFilter !== 'ALL' ? `?status=${statusFilter}` : '';
      setItems(await api(`admin/duplicates/${qs}`));
    } catch (err) {
      setNote(['danger', err.message]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(filter); }, [filter]);

  const decide = async (id, review_status) => {
    setNote(null);
    try {
      await api(`admin/duplicates/${id}/`, 'PATCH', { review_status });
      setNote(['success', `Updated review status to ${review_status}. No records were deleted or merged.`]);
      await load(filter);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <div className="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
        <div>
          <h2 className="mb-0">Duplicate review queue</h2>
          <small className="text-secondary">Flagged pairs are never auto-deleted or auto-merged.</small>
        </div>
        <select className="form-select w-auto" aria-label="Filter status" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="PENDING">Pending</option>
          <option value="CONFIRMED_DUPLICATE">Confirmed duplicate</option>
          <option value="NOT_DUPLICATE">Not a duplicate</option>
          <option value="DISMISSED">Dismissed</option>
          <option value="ALL">All</option>
        </select>
      </div>

      {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
      {loading ? <p>Loading duplicate queue…</p> : !items.length ? (
        <p className="sheet">No duplicate review items in this view.</p>
      ) : (
        items.map((item) => (
          <article key={item.id} className="sheet">
            <header className="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-2">
              <div>
                <span className="badge text-bg-warning me-2">{item.similarity}% match</span>
                <span className="badge text-bg-secondary">{item.review_status}</span>
              </div>
              <small className="text-secondary">{item.reason}</small>
            </header>
            <div className="row g-3 mb-3">
              {[item.candidate_a, item.candidate_b].map((c, idx) => (
                <div key={c.id} className="col-md-6">
                  <div className="border rounded p-2 h-100 bg-light">
                    <div className="fw-semibold">Candidate {idx === 0 ? 'A' : 'B'}: {c.full_name || '—'}</div>
                    <div className="small text-secondary">{c.email}</div>
                    <div className="small">Phone: {c.normalized_phone || c.phone || '—'}</div>
                    <div className="small">Location: {c.location || '—'}</div>
                    <div className="small">Source: {c.source}</div>
                  </div>
                </div>
              ))}
            </div>
            <div className="d-flex flex-wrap gap-2">
              <button className="btn btn-sm btn-outline-danger" onClick={() => decide(item.id, 'CONFIRMED_DUPLICATE')}>
                Confirm duplicate
              </button>
              <button className="btn btn-sm btn-outline-success" onClick={() => decide(item.id, 'NOT_DUPLICATE')}>
                Not a duplicate
              </button>
              <button className="btn btn-sm btn-outline-secondary" onClick={() => decide(item.id, 'DISMISSED')}>
                Dismiss
              </button>
            </div>
          </article>
        ))
      )}
    </>
  );
}

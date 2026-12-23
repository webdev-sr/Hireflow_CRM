import { useEffect, useState } from 'react';
import { api } from './api';
import { useStore } from './store';

export default function CampaignsPage() {
  const { jobs } = useStore();
  const [segments, setSegments] = useState([]);
  const [campaigns, setCampaigns] = useState([]);
  const [segForm, setSegForm] = useState({ name: '', skills: '', location: '' });
  const [campForm, setCampForm] = useState({ segmentId: '', jobId: '', name: '', subject: '', body: '' });
  const [note, setNote] = useState(null);

  const load = async () => {
    try {
      const [s, c] = await Promise.all([api('segments/'), api('campaigns/')]);
      setSegments(s);
      setCampaigns(c);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  useEffect(() => { load(); }, []);

  const createSegment = async (e) => {
    e.preventDefault();
    setNote(null);
    try {
      await api('segments/', 'POST', {
        name: segForm.name,
        skills: segForm.skills,
        location: segForm.location,
      });
      setSegForm({ name: '', skills: '', location: '' });
      setNote(['success', 'Segment created. Only opted-in candidates are eligible for campaigns.']);
      await load();
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  const createCampaign = async (e) => {
    e.preventDefault();
    setNote(null);
    try {
      await api('campaigns/', 'POST', {
        segmentId: campForm.segmentId,
        jobId: campForm.jobId || null,
        name: campForm.name,
        subject: campForm.subject,
        body: campForm.body,
      });
      setCampForm({ segmentId: '', jobId: '', name: '', subject: '', body: '' });
      setNote(['success', 'Campaign saved as DRAFT. Approve before sending.']);
      await load();
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  const action = async (id, verb) => {
    setNote(null);
    try {
      const res = await api(`campaigns/${id}/${verb}/`, 'POST');
      if (verb === 'send') {
        setNote(['success', `Sent: ${res.sent_count}, excluded (opt-out): ${res.skipped_opt_out}, failed: ${res.failed_count}.`]);
      } else {
        setNote(['success', `Campaign ${verb}d.`]);
      }
      await load();
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <h2>Segments &amp; job-alert campaigns</h2>
      <p className="text-secondary">Opted-out candidates are always excluded. Campaigns require explicit approval before sending.</p>
      {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}

      <div className="row g-3 mb-3">
        <div className="col-lg-5">
          <form onSubmit={createSegment} className="sheet h-100 mb-0">
            <h3 className="h5">Create segment</h3>
            <label className="form-label d-block mb-2">Segment name
              <input className="form-control mt-1" required value={segForm.name} onChange={(e) => setSegForm({ ...segForm, name: e.target.value })} />
            </label>
            <label className="form-label d-block mb-2">Skills (comma separated)
              <input className="form-control mt-1" placeholder="Python, React" value={segForm.skills} onChange={(e) => setSegForm({ ...segForm, skills: e.target.value })} />
            </label>
            <label className="form-label d-block mb-3">Location
              <input className="form-control mt-1" placeholder="Chennai" value={segForm.location} onChange={(e) => setSegForm({ ...segForm, location: e.target.value })} />
            </label>
            <button className="btn btn-primary btn-sm">Save segment</button>
          </form>
        </div>

        <div className="col-lg-7">
          <form onSubmit={createCampaign} className="sheet h-100 mb-0">
            <h3 className="h5">Create job-alert campaign (DRAFT)</h3>
            <div className="row g-2 mb-2">
              <div className="col-md-6">
                <label className="form-label d-block mb-0">Segment
                  <select className="form-select mt-1" required value={campForm.segmentId} onChange={(e) => setCampForm({ ...campForm, segmentId: e.target.value })}>
                    <option value="">Choose segment</option>
                    {segments.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.opted_in_count} opted-in, {s.excluded_opt_out_count} opted-out)
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="col-md-6">
                <label className="form-label d-block mb-0">Optional job
                  <select className="form-select mt-1" value={campForm.jobId} onChange={(e) => setCampForm({ ...campForm, jobId: e.target.value })}>
                    <option value="">None</option>
                    {jobs.map((j) => <option key={j.id} value={j.id}>{j.title}</option>)}
                  </select>
                </label>
              </div>
            </div>
            <label className="form-label d-block mb-2">Campaign name
              <input className="form-control mt-1" required value={campForm.name} onChange={(e) => setCampForm({ ...campForm, name: e.target.value })} />
            </label>
            <label className="form-label d-block mb-2">Subject
              <input className="form-control mt-1" required value={campForm.subject} onChange={(e) => setCampForm({ ...campForm, subject: e.target.value })} />
            </label>
            <label className="form-label d-block mb-3">Body
              <textarea className="form-control mt-1" rows="3" required value={campForm.body} onChange={(e) => setCampForm({ ...campForm, body: e.target.value })} />
            </label>
            <button className="btn btn-primary btn-sm">Save draft campaign</button>
          </form>
        </div>
      </div>

      <section className="sheet">
        <h3 className="h5">Segments ({segments.length})</h3>
        {!segments.length ? <p className="mb-0 text-secondary">No segments yet.</p> : (
          <div className="table-responsive">
            <table className="table table-sm mb-0">
              <thead><tr><th>Name</th><th>Skills</th><th>Location</th><th>Opted-in</th><th>Opted-out (excluded)</th></tr></thead>
              <tbody>
                {segments.map((s) => (
                  <tr key={s.id}>
                    <td>{s.name}</td>
                    <td>{(s.skills_json || []).join(', ') || 'Any'}</td>
                    <td>{s.location || 'Any'}</td>
                    <td className="text-success fw-semibold">{s.opted_in_count}</td>
                    <td className="text-secondary">{s.excluded_opt_out_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="sheet">
        <h3 className="h5">Campaigns ({campaigns.length})</h3>
        {!campaigns.length ? <p className="mb-0 text-secondary">No campaigns yet.</p> : campaigns.map((c) => (
          <article key={c.id} className="border rounded p-3 mb-2">
            <div className="d-flex justify-content-between flex-wrap gap-2">
              <div>
                <strong>{c.name}</strong> · <span className="text-secondary small">{c.segmentName}</span>
              </div>
              <span className={`badge ${c.status === 'SENT' ? 'text-bg-success' : c.status === 'APPROVED' ? 'text-bg-primary' : c.status === 'REJECTED' ? 'text-bg-danger' : 'text-bg-warning'}`}>
                {c.status}
              </span>
            </div>
            <div className="small mt-1"><strong>Subject:</strong> {c.subject}</div>
            <div className="d-flex flex-wrap gap-2 mt-2">
              {c.status === 'DRAFT' && (
                <>
                  <button className="btn btn-sm btn-success" onClick={() => action(c.id, 'approve')}>Approve</button>
                  <button className="btn btn-sm btn-outline-danger" onClick={() => action(c.id, 'reject')}>Reject</button>
                </>
              )}
              {c.status === 'APPROVED' && (
                <button className="btn btn-sm btn-primary" onClick={() => action(c.id, 'send')}>Send to opted-in</button>
              )}
            </div>
            {c.events?.length > 0 && (
              <div className="small text-secondary mt-2">
                Events: {c.events.filter((e) => e.event_type === 'SENT').length} sent,{' '}
                {c.events.filter((e) => e.event_type === 'SKIPPED_OPT_OUT').length} excluded (opt-out).
              </div>
            )}
          </article>
        ))}
      </section>
    </>
  );
}

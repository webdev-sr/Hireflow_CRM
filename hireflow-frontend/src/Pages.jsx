import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useStore } from './store';
import { parseSkills } from './matching';

export function Launch() {
  const { user } = useStore();
  return (
    <section className="launch">
      <h1>Hiring, with the reasons shown.</h1>
      <p>Apply with your resume, or post a role and see how each applicant matches it, skill by skill.</p>
      <div className="d-flex flex-wrap gap-2">
        {!user && (
          <>
            <Link to="/login" className="btn btn-primary btn-lg">Sign in</Link>
            <Link to="/register" className="btn btn-outline-primary btn-lg">Candidate register</Link>
          </>
        )}
        {user?.role === 'CANDIDATE' && (
          <>
            <Link to="/jobs" className="btn btn-primary btn-lg">Browse open jobs</Link>
            <Link to="/my-applications" className="btn btn-outline-primary btn-lg">My applications</Link>
          </>
        )}
        {(user?.role === 'RECRUITER' || user?.role === 'ADMIN') && (
          <>
            <Link to="/recruiter" className="btn btn-primary btn-lg">Upload job description</Link>
            <Link to="/hr" className="btn btn-outline-primary btn-lg">HR review</Link>
          </>
        )}
      </div>
    </section>
  );
}

const Field = ({ label, ...props }) => (
  <label className="form-label d-block mb-3">{label}<input className="form-control mt-1" {...props} /></label>
);

export function JobsBrowse() {
  const { jobs, applications } = useStore();
  const appliedIds = new Set(applications.map((a) => a.jobId));
  if (!jobs.length) return <p>No published jobs are open right now. Check back soon.</p>;

  return (
    <>
      <h2>Open jobs</h2>
      {jobs.map((j) => (
        <article key={j.id} className="sheet">
          <div className="d-flex justify-content-between align-items-start flex-wrap gap-2">
            <div>
              <h3 className="mb-1">{j.title}</h3>
              <div className="text-secondary small">
                {j.location || 'Location flexible'} · {j.experience || 'Experience open'}
                {j.closing_date ? ` · Closes ${j.closing_date}` : ''}
              </div>
            </div>
            {appliedIds.has(j.id) ? (
              <span className="badge text-bg-success">Applied</span>
            ) : (
              <Link to={`/apply?job=${j.id}`} className="btn btn-primary btn-sm">Apply now</Link>
            )}
          </div>
          {j.description && <p className="mt-2 mb-2">{j.description}</p>}
          <div className="d-flex flex-wrap gap-1 mt-2">
            {(j.required || []).map((s) => <span key={`r-${s}`} className="badge text-bg-primary">{s}</span>)}
            {(j.preferred || []).map((s) => <span key={`p-${s}`} className="badge text-bg-light border text-dark">{s}</span>)}
          </div>
        </article>
      ))}
    </>
  );
}

export function Apply() {
  const [searchParams] = useSearchParams();
  const { user, jobs, resumes, uploadResume, addApplication } = useStore();
  const initialJob = searchParams.get('job') || '';
  const blank = {
    jobId: initialJob,
    resumeId: '',
    name: user?.full_name || '',
    phone: user?.phone || '',
    resume: '',
  };
  const [f, setF] = useState(blank);
  const [uploadMsg, setUploadMsg] = useState('');
  const [uploadErr, setUploadErr] = useState('');
  const [note, setNote] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  useEffect(() => {
    if (initialJob) setF((p) => ({ ...p, jobId: initialJob }));
  }, [initialJob]);

  const handleFileUpload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    setUploadErr('');
    setUploadMsg('Uploading and validating resume on the server…');
    try {
      const saved = await uploadResume(file);
      setF((p) => ({ ...p, resumeId: saved.id, resume: saved.extracted_text || '' }));
      setUploadMsg(
        saved.extracted_text
          ? `Uploaded ${saved.original_filename}. Review the extracted text below.`
          : `Uploaded ${saved.original_filename}, but no text was found (scanned file?). You can enter it below.`
      );
    } catch (err) {
      setUploadMsg('');
      setUploadErr(err.message);
    }
  };

  const selectExistingResume = (e) => {
    const id = e.target.value;
    const found = resumes.find((r) => r.id === id);
    setF((p) => ({ ...p, resumeId: id, resume: found?.extracted_text || p.resume }));
    setUploadErr('');
    setUploadMsg(found ? `Using uploaded file: ${found.original_filename}` : '');
  };

  const submit = async (e) => {
    e.preventDefault();
    const form = e.target;
    if (!f.resumeId && !f.resume.trim()) {
      return setNote(['danger', 'Upload a PDF/DOCX resume or enter your resume text.']);
    }
    setNote(['info', 'Submitting your application…']);
    try {
      // Email and candidate identity are taken strictly from the authenticated user on the backend.
      await addApplication({
        jobId: f.jobId,
        resumeId: f.resumeId || null,
        name: f.name.trim(),
        phone: f.phone.trim(),
        resume: f.resume,
      });
      setF({ ...blank, jobId: '' });
      setUploadMsg('');
      setUploadErr('');
      form.reset();
      setNote(['success', 'Application submitted. Track it under My applications.']);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  if (!jobs.length) return <p>No open published jobs yet. Check back soon.</p>;
  return (
    <form onSubmit={submit} className="sheet">
      <h2>Apply for a job</h2>
      <label className="form-label d-block mb-3">Job
        <select className="form-select mt-1" required value={f.jobId} onChange={set('jobId')}>
          <option value="">Choose a job</option>
          {jobs.map((j) => (
            <option key={j.id} value={j.id}>
              {j.title}{j.closing_date ? ` (closes ${j.closing_date})` : ''}
            </option>
          ))}
        </select>
      </label>
      <Field label="Full name" required value={f.name} onChange={set('name')} />
      <Field label="Account email" type="email" value={user?.email || ''} readOnly disabled />
      <Field label="Phone" type="tel" value={f.phone} onChange={set('phone')} />

      <div className="mb-3">
        <label className="form-label">Resume file (PDF or DOCX, max 5 MB)</label>
        <input type="file" accept=".pdf,.docx" className="form-control" onChange={handleFileUpload} />
        {uploadMsg && <div className="form-text text-success" role="status">{uploadMsg}</div>}
        {uploadErr && <div className="form-text text-danger" role="alert">{uploadErr}</div>}
      </div>

      {resumes.length > 0 && (
        <label className="form-label d-block mb-3">Or reuse a previously uploaded resume
          <select className="form-select mt-1" value={f.resumeId} onChange={selectExistingResume}>
            <option value="">None selected</option>
            {resumes.map((r) => (
              <option key={r.id} value={r.id}>
                {r.original_filename} ({Math.round(r.file_size / 1024)} KB)
              </option>
            ))}
          </select>
        </label>
      )}

      <label className="form-label d-block mb-3">Extracted resume text (editable fallback)
        <textarea className="form-control mt-1" rows="7" value={f.resume} onChange={set('resume')} />
      </label>

      {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
      <button className="btn btn-primary">Submit application</button>
    </form>
  );
}

export function Recruiter() {
  const { jobs, addJob, updateJob } = useStore();
  const blank = {
    title: '',
    location: '',
    experience: '',
    status: 'PUBLISHED',
    closing_date: '',
    required: '',
    preferred: '',
    description: '',
  };
  const [f, setF] = useState(blank);
  const [note, setNote] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    const required = parseSkills(f.required);
    if (!required.length) return setNote(['danger', 'Add at least one required skill.']);
    const preferred = parseSkills(f.preferred).filter((s) => !required.includes(s));
    try {
      await addJob({
        title: f.title,
        location: f.location,
        experience: f.experience,
        description: f.description,
        status: f.status,
        closing_date: f.closing_date || null,
        required,
        preferred,
      });
      setF(blank);
      setNote(['success', 'Job saved.']);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  const changeState = async (id, nextStatus) => {
    try {
      await updateJob(id, { status: nextStatus });
      setNote(['success', `Job status updated to ${nextStatus}.`]);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <form onSubmit={submit} className="sheet">
        <h2>Post a job</h2>
        <Field label="Job title" required value={f.title} onChange={set('title')} />
        <div className="row g-3">
          <div className="col-md-6"><Field label="Location" value={f.location} onChange={set('location')} /></div>
          <div className="col-md-6"><Field label="Experience" placeholder="Fresher, 1–2 years" value={f.experience} onChange={set('experience')} /></div>
        </div>
        <div className="row g-3 mb-3">
          <div className="col-md-6">
            <label className="form-label d-block">Status
              <select className="form-select mt-1" value={f.status} onChange={set('status')}>
                <option value="DRAFT">Draft</option>
                <option value="PUBLISHED">Published</option>
                <option value="CLOSED">Closed</option>
              </select>
            </label>
          </div>
          <div className="col-md-6">
            <label className="form-label d-block">Closing date
              <input className="form-control mt-1" type="date" value={f.closing_date} onChange={set('closing_date')} />
            </label>
          </div>
        </div>
        <Field label="Required skills (comma separated)" required placeholder="Python, SQL, React" value={f.required} onChange={set('required')} />
        <Field label="Preferred skills (comma separated)" placeholder="Celery, Redis" value={f.preferred} onChange={set('preferred')} />
        <label className="form-label d-block mb-3">Job description
          <textarea className="form-control mt-1" rows="6" value={f.description} onChange={set('description')} />
        </label>
        {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
        <button className="btn btn-primary">Save job</button>
      </form>

      <section className="sheet">
        <h3>My jobs ({jobs.length})</h3>
        {!jobs.length ? <p className="mb-0">No jobs yet.</p> : (
          <div className="table-responsive">
            <table className="table mb-0">
              <thead><tr><th>Title</th><th>Status</th><th>Closing</th><th /></tr></thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td>{j.title}</td>
                    <td>
                      <span className={`badge ${j.status === 'PUBLISHED' ? 'text-bg-success' : j.status === 'CLOSED' ? 'text-bg-danger' : 'text-bg-secondary'}`}>
                        {j.status}
                      </span>
                    </td>
                    <td>{j.closing_date || '—'}</td>
                    <td className="text-end">
                      {j.status !== 'PUBLISHED' && (
                        <button type="button" className="btn btn-sm btn-outline-success me-1" onClick={() => changeState(j.id, 'PUBLISHED')}>Publish</button>
                      )}
                      {j.status !== 'DRAFT' && (
                        <button type="button" className="btn btn-sm btn-outline-secondary me-1" onClick={() => changeState(j.id, 'DRAFT')}>Draft</button>
                      )}
                      {j.status !== 'CLOSED' && (
                        <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => changeState(j.id, 'CLOSED')}>Close</button>
                      )}
                    </td>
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

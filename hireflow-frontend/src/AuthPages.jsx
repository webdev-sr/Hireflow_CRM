import { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useStore } from './store';

export function roleHome(role) {
  if (role === 'ADMIN' || role === 'RECRUITER') return '/hr';
  return '/apply';
}

export function RequireAuth({ roles, children }) {
  const { user, authLoading } = useStore();
  const location = useLocation();

  if (authLoading) return <p>Checking your session…</p>;
  if (!user) return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  if (roles && !roles.includes(user.role)) {
    return (
      <section className="sheet">
        <h2>Access denied</h2>
        <p>Your role ({user.role}) does not have permission to open this page.</p>
        <Link to={roleHome(user.role)} className="btn btn-primary">Go back</Link>
      </section>
    );
  }
  return children;
}

export function Login() {
  const { user, login } = useStore();
  const navigate = useNavigate();
  const location = useLocation();
  const [f, setF] = useState({ email: '', password: '' });
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={roleHome(user.role)} replace />;

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    setBusy(true);
    try {
      const signedIn = await login(f.email.trim(), f.password);
      navigate(location.state?.from || roleHome(signedIn.role), { replace: true });
    } catch (error) {
      setErr(error.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="sheet">
      <h2>Login</h2>
      <label className="form-label d-block mb-3">Email
        <input className="form-control mt-1" type="email" required value={f.email}
          onChange={(e) => setF({ ...f, email: e.target.value })} />
      </label>
      <label className="form-label d-block mb-3">Password
        <input className="form-control mt-1" type="password" required value={f.password}
          onChange={(e) => setF({ ...f, password: e.target.value })} />
      </label>
      {err && <div className="alert alert-danger">{err}</div>}
      <button className="btn btn-primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      <p className="mt-3 mb-0">New candidate? <Link to="/register">Create an account</Link>.</p>
    </form>
  );
}

export function Register() {
  const { user, register } = useStore();
  const navigate = useNavigate();
  const [f, setF] = useState({ full_name: '', email: '', phone: '', password: '' });
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={roleHome(user.role)} replace />;

  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    setBusy(true);
    try {
      await register({
        full_name: f.full_name.trim(),
        email: f.email.trim(),
        phone: f.phone.trim(),
        password: f.password,
      });
      navigate('/apply', { replace: true });
    } catch (error) {
      setErr(error.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="sheet">
      <h2>Candidate registration</h2>
      <p className="text-secondary">Public registration creates candidate accounts only.</p>
      <label className="form-label d-block mb-3">Full name
        <input className="form-control mt-1" required value={f.full_name} onChange={set('full_name')} />
      </label>
      <label className="form-label d-block mb-3">Email
        <input className="form-control mt-1" type="email" required value={f.email} onChange={set('email')} />
      </label>
      <label className="form-label d-block mb-3">Phone
        <input className="form-control mt-1" type="tel" value={f.phone} onChange={set('phone')} />
      </label>
      <label className="form-label d-block mb-3">Password
        <input className="form-control mt-1" type="password" minLength={8} required value={f.password} onChange={set('password')} />
      </label>
      {err && <div className="alert alert-danger">{err}</div>}
      <button className="btn btn-primary" disabled={busy}>{busy ? 'Creating account…' : 'Register'}</button>
      <p className="mt-3 mb-0">Already have an account? <Link to="/login">Sign in</Link>.</p>
    </form>
  );
}

export function MyApplications() {
  const { applications, withdrawApplication } = useStore();
  const [note, setNote] = useState(null);

  if (!applications.length) {
    return <p>You have not submitted any applications yet. <Link to="/jobs">Browse open jobs.</Link></p>;
  }

  const handleWithdraw = async (id) => {
    if (!window.confirm('Withdraw this application? This action cannot be undone.')) return;
    setNote(null);
    try {
      await withdrawApplication(id);
      setNote(['success', 'Application withdrawn.']);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <h2>My applications</h2>
      {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
      {applications.map((a) => {
        const canWithdraw = (a.allowed_transitions || []).includes('WITHDRAWN');
        return (
          <article key={a.id} className="sheet">
            <div className="d-flex justify-content-between align-items-center flex-wrap gap-2">
              <h3 className="mb-0">{a.jobTitle || 'Job'}</h3>
              <span className="badge text-bg-secondary">{a.status}</span>
            </div>
            <p className="text-secondary mb-1 mt-2">
              Email: {a.email} · Parse status:{' '}
              <span className={`badge ${a.parse_status === 'OK' ? 'text-bg-success' : a.parse_status === 'PENDING' ? 'text-bg-warning' : 'text-bg-danger'}`}>
                {a.parse_status}
              </span>
              {a.resumeFilename ? ` · Resume: ${a.resumeFilename}` : ''}
            </p>
            {a.parsed?.summary && <p className="mb-2"><strong>AI summary:</strong> {a.parsed.summary}</p>}
            {a.interviews?.length > 0 && (
              <div className="mt-2 pt-2 border-top small">
                <strong>Scheduled interviews:</strong>
                <ul className="mb-0 mt-1">
                  {a.interviews.map((iv) => (
                    <li key={iv.id}>
                      <strong>{iv.round_name}</strong> — {new Date(iv.scheduled_at).toLocaleString()} ({iv.status})
                      {iv.location_or_link ? ` · ${iv.location_or_link}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {a.status_history?.length > 0 && (
              <div className="mt-2 pt-2 border-top">
                <strong className="small">Status history:</strong>
                <ul className="small mb-0 mt-1">
                  {a.status_history.map((h) => (
                    <li key={h.id}>
                      <strong>{h.new_status}</strong>
                      {h.old_status ? ` (from ${h.old_status})` : ''}
                      {h.note ? ` — ${h.note}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {canWithdraw && (
              <button
                type="button"
                className="btn btn-outline-danger btn-sm mt-3"
                onClick={() => handleWithdraw(a.id)}
              >
                Withdraw application
              </button>
            )}
          </article>
        );
      })}
    </>
  );
}

export function AdminRecruiters() {
  const { recruiters, createRecruiter, setRecruiterActive } = useStore();
  const blank = { full_name: '', email: '', department: '', password: '' };
  const [f, setF] = useState(blank);
  const [note, setNote] = useState(null);

  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    try {
      await createRecruiter({
        full_name: f.full_name.trim(),
        email: f.email.trim(),
        department: f.department.trim(),
        password: f.password,
      });
      setF(blank);
      setNote(['success', 'Recruiter account created.']);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  const toggleActive = async (rec) => {
    try {
      await setRecruiterActive(rec.id, !rec.is_active);
      setNote(['success', `${rec.email} ${rec.is_active ? 'deactivated' : 'reactivated'}.`]);
    } catch (err) {
      setNote(['danger', err.message]);
    }
  };

  return (
    <>
      <form onSubmit={submit} className="sheet">
        <h2>Manage recruiters</h2>
        <p className="text-secondary">Create recruiter accounts or deactivate access.</p>
        <label className="form-label d-block mb-3">Full name
          <input className="form-control mt-1" required value={f.full_name} onChange={set('full_name')} />
        </label>
        <label className="form-label d-block mb-3">Email
          <input className="form-control mt-1" type="email" required value={f.email} onChange={set('email')} />
        </label>
        <label className="form-label d-block mb-3">Department
          <input className="form-control mt-1" value={f.department} onChange={set('department')} />
        </label>
        <label className="form-label d-block mb-3">Temporary password
          <input className="form-control mt-1" type="password" minLength={8} required value={f.password} onChange={set('password')} />
        </label>
        {note && <div className={`alert alert-${note[0]}`}>{note[1]}</div>}
        <button className="btn btn-primary">Create recruiter</button>
      </form>

      <section className="sheet">
        <h3>Recruiter accounts ({recruiters.length})</h3>
        {!recruiters.length ? (
          <p className="mb-0">No recruiters yet.</p>
        ) : (
          <div className="table-responsive">
            <table className="table mb-0">
              <thead><tr><th>Name</th><th>Email</th><th>Department</th><th>Status</th><th /></tr></thead>
              <tbody>
                {recruiters.map((r) => (
                  <tr key={r.id}>
                    <td>{r.full_name || '—'}</td>
                    <td>{r.email}</td>
                    <td>{r.department || '—'}</td>
                    <td>
                      <span className={`badge ${r.is_active ? 'text-bg-success' : 'text-bg-secondary'}`}>
                        {r.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="text-end">
                      <button
                        type="button"
                        className={`btn btn-sm ${r.is_active ? 'btn-outline-danger' : 'btn-outline-success'}`}
                        onClick={() => toggleActive(r)}
                      >
                        {r.is_active ? 'Deactivate' : 'Reactivate'}
                      </button>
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

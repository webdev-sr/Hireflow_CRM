import { useState } from 'react';
import { useStore } from './store';

const STAGES = [
  'SUBMITTED',
  'UNDER_REVIEW',
  'SHORTLISTED',
  'INTERVIEW_SCHEDULED',
  'INTERVIEW_COMPLETED',
  'OFFERED',
  'HIRED',
  'REJECTED',
  'WITHDRAWN',
];

const STAGE_LABEL = {
  SUBMITTED: 'Submitted',
  UNDER_REVIEW: 'Under review',
  SHORTLISTED: 'Shortlisted',
  INTERVIEW_SCHEDULED: 'Interview scheduled',
  INTERVIEW_COMPLETED: 'Interview completed',
  OFFERED: 'Offered',
  HIRED: 'Hired',
  REJECTED: 'Rejected',
  WITHDRAWN: 'Withdrawn',
};

function InterviewForm({ applicationId, onSave, onCancel }) {
  const [f, setF] = useState({
    round_name: 'Technical Round',
    scheduled_at: '',
    duration_minutes: 45,
    location_or_link: '',
    interviewer_name: '',
  });
  const [err, setErr] = useState('');
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    try {
      await onSave(applicationId, {
        ...f,
        duration_minutes: Number(f.duration_minutes) || 45,
        scheduled_at: new Date(f.scheduled_at).toISOString(),
      });
    } catch (error) {
      setErr(error.message);
    }
  };

  return (
    <form onSubmit={submit} className="border rounded p-2 mt-2 bg-light small">
      <div className="fw-semibold mb-1">Schedule interview</div>
      <input className="form-control form-control-sm mb-1" placeholder="Round name" required value={f.round_name} onChange={set('round_name')} />
      <input className="form-control form-control-sm mb-1" type="datetime-local" required value={f.scheduled_at} onChange={set('scheduled_at')} />
      <div className="row g-1 mb-1">
        <div className="col-5">
          <input className="form-control form-control-sm" type="number" min={15} max={480} value={f.duration_minutes} onChange={set('duration_minutes')} />
        </div>
        <div className="col-7">
          <input className="form-control form-control-sm" placeholder="Interviewer" value={f.interviewer_name} onChange={set('interviewer_name')} />
        </div>
      </div>
      <input className="form-control form-control-sm mb-1" placeholder="Meeting link / room" value={f.location_or_link} onChange={set('location_or_link')} />
      {err && <div className="text-danger mb-1">{err}</div>}
      <button className="btn btn-primary btn-sm me-1">Save</button>
      <button type="button" className="btn btn-outline-secondary btn-sm" onClick={onCancel}>Cancel</button>
    </form>
  );
}

function FeedbackForm({ interviewId, onSave, onCancel }) {
  const [f, setF] = useState({
    rating: 4,
    recommendation: 'YES',
    strengths: '',
    concerns: '',
    notes: '',
    mark_completed: true,
  });
  const [err, setErr] = useState('');
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    try {
      await onSave(interviewId, { ...f, rating: Number(f.rating) });
    } catch (error) {
      setErr(error.message);
    }
  };

  return (
    <form onSubmit={submit} className="border rounded p-2 mt-1 bg-white small">
      <div className="row g-1 mb-1">
        <div className="col-4">
          <select className="form-select form-select-sm" value={f.rating} onChange={set('rating')}>
            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}/5</option>)}
          </select>
        </div>
        <div className="col-8">
          <select className="form-select form-select-sm" value={f.recommendation} onChange={set('recommendation')}>
            <option value="STRONG_YES">Strong yes</option>
            <option value="YES">Yes</option>
            <option value="NEUTRAL">Neutral</option>
            <option value="NO">No</option>
          </select>
        </div>
      </div>
      <input className="form-control form-control-sm mb-1" placeholder="Strengths" value={f.strengths} onChange={set('strengths')} />
      <input className="form-control form-control-sm mb-1" placeholder="Concerns" value={f.concerns} onChange={set('concerns')} />
      <textarea className="form-control form-control-sm mb-1" rows="2" placeholder="Notes" value={f.notes} onChange={set('notes')} />
      <label className="form-check-label d-block mb-1">
        <input className="form-check-input me-1" type="checkbox" checked={f.mark_completed} onChange={set('mark_completed')} />
        Mark interview completed
      </label>
      {err && <div className="text-danger mb-1">{err}</div>}
      <button className="btn btn-primary btn-sm me-1">Submit feedback</button>
      <button type="button" className="btn btn-outline-secondary btn-sm" onClick={onCancel}>Cancel</button>
    </form>
  );
}

export default function PipelinePage() {
  const { jobs, applications, setStatus, scheduleInterview, updateInterview, submitFeedback } = useStore();
  const [jobId, setJobId] = useState('');
  const [schedulingId, setSchedulingId] = useState(null);
  const [feedbackId, setFeedbackId] = useState(null);
  const [historyId, setHistoryId] = useState(null);
  const [actionErr, setActionErr] = useState('');

  const job = jobs.find((j) => j.id === jobId) || jobs[0];
  if (!job) return <p>No jobs yet. Post a job to manage the pipeline.</p>;

  const jobApps = applications.filter((a) => a.jobId === job.id);

  const run = async (fn, ...args) => {
    setActionErr('');
    try {
      await fn(...args);
      return true;
    } catch (e) {
      setActionErr(e.message);
      return false;
    }
  };

  return (
    <>
      <div className="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
        <h2 className="mb-0">Hiring pipeline</h2>
        <select className="form-select w-auto" aria-label="Job" value={job.id} onChange={(e) => setJobId(e.target.value)}>
          {jobs.map((j) => <option key={j.id} value={j.id}>{j.title}</option>)}
        </select>
      </div>
      {actionErr && <div className="alert alert-danger">{actionErr}</div>}

      <div className="row g-3">
        {STAGES.map((stage) => {
          const items = jobApps.filter((a) => a.status === stage);
          return (
            <div key={stage} className="col-md-6 col-xl-4">
              <section className="sheet h-100 mb-0 p-3">
                <header className="d-flex justify-content-between align-items-center mb-2 pb-1 border-bottom">
                  <strong className="small text-uppercase">{STAGE_LABEL[stage]}</strong>
                  <span className="badge text-bg-secondary">{items.length}</span>
                </header>
                {!items.length && <p className="text-secondary small mb-0">No candidates</p>}

                {items.map((a) => {
                  const score = a.match_result ? Math.round(a.match_result.score) : null;
                  const terminal = ['HIRED', 'REJECTED', 'WITHDRAWN'].includes(a.status);
                  return (
                    <article key={a.id} className="border rounded p-2 mb-2 bg-white">
                      <div className="d-flex justify-content-between align-items-start gap-2">
                        <div>
                          <div className="fw-semibold">{a.name}</div>
                          <div className="small text-secondary">{a.email}</div>
                        </div>
                        {score !== null && (
                          <span className={`badge ${score >= 60 ? 'text-bg-success' : 'text-bg-light border text-dark'}`}>
                            {score}%
                          </span>
                        )}
                      </div>

                      {(a.allowed_transitions || []).length > 0 && (
                        <div className="d-flex flex-wrap gap-1 mt-2">
                          {a.allowed_transitions.map((next) => (
                            <button
                              key={next}
                              type="button"
                              className={`btn btn-sm py-0 px-2 ${next === 'REJECTED' ? 'btn-outline-danger' : 'btn-outline-primary'}`}
                              onClick={() => run(setStatus, a.id, next)}
                            >
                              → {STAGE_LABEL[next]}
                            </button>
                          ))}
                        </div>
                      )}

                      <div className="d-flex flex-wrap gap-1 mt-2">
                        {!terminal && (
                          <button
                            type="button"
                            className="btn btn-sm btn-outline-success py-0 px-2"
                            onClick={() => setSchedulingId(schedulingId === a.id ? null : a.id)}
                          >
                            + Interview
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-secondary py-0 px-2"
                          onClick={() => setHistoryId(historyId === a.id ? null : a.id)}
                        >
                          History ({a.status_history?.length || 0})
                        </button>
                      </div>

                      {schedulingId === a.id && (
                        <InterviewForm
                          applicationId={a.id}
                          onSave={async (id, payload) => {
                            await scheduleInterview(id, payload);
                            setSchedulingId(null);
                          }}
                          onCancel={() => setSchedulingId(null)}
                        />
                      )}

                      {historyId === a.id && a.status_history?.length > 0 && (
                        <ul className="small mt-2 mb-0 ps-3 text-secondary">
                          {a.status_history.map((h) => (
                            <li key={h.id}>
                              <strong>{h.new_status}</strong>
                              {h.old_status ? ` from ${h.old_status}` : ''}
                              {h.note ? ` — ${h.note}` : ''}
                            </li>
                          ))}
                        </ul>
                      )}

                      {a.interviews?.length > 0 && (
                        <div className="mt-2 pt-2 border-top small">
                          <div className="fw-semibold mb-1">Interviews</div>
                          {a.interviews.map((iv) => (
                            <div key={iv.id} className="bg-light rounded p-2 mb-1">
                              <div className="d-flex justify-content-between gap-1">
                                <span><strong>R{iv.round_number}:</strong> {iv.round_name}</span>
                                <span className="badge text-bg-secondary">{iv.status}</span>
                              </div>
                              <div className="text-secondary">
                                {new Date(iv.scheduled_at).toLocaleString()} ({iv.duration_minutes}m)
                              </div>
                              {iv.location_or_link && <div className="text-truncate">{iv.location_or_link}</div>}
                              <div className="d-flex flex-wrap gap-1 mt-1">
                                {iv.status === 'SCHEDULED' && (
                                  <button
                                    type="button"
                                    className="btn btn-sm btn-outline-success py-0 px-1"
                                    onClick={() => run(updateInterview, iv.id, { status: 'COMPLETED' })}
                                  >
                                    Complete
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="btn btn-sm btn-outline-primary py-0 px-1"
                                  onClick={() => setFeedbackId(feedbackId === iv.id ? null : iv.id)}
                                >
                                  + Feedback ({iv.feedback?.length || 0})
                                </button>
                              </div>
                              {iv.feedback?.map((fb) => (
                                <div key={fb.id} className="mt-1 border-top pt-1 text-secondary">
                                  <strong>{fb.rating}/5 · {fb.recommendation}</strong>
                                  {fb.notes ? ` — ${fb.notes}` : ''}
                                </div>
                              ))}
                              {feedbackId === iv.id && (
                                <FeedbackForm
                                  interviewId={iv.id}
                                  onSave={async (id, payload) => {
                                    await submitFeedback(id, payload);
                                    setFeedbackId(null);
                                  }}
                                  onCancel={() => setFeedbackId(null)}
                                />
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </article>
                  );
                })}
              </section>
            </div>
          );
        })}
      </div>
    </>
  );
}

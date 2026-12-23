import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api, clearTokens, getTokens, setAuthFailureHandler, setTokens } from './api';

const Ctx = createContext(null);

export function StoreProvider({ children }) {
  const [user, setUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [data, setData] = useState({ jobs: [], applications: [], resumes: [], recruiters: [] });
  const [error, setError] = useState('');

  const clearSession = useCallback(() => {
    clearTokens();
    setUser(null);
    setData({ jobs: [], applications: [], resumes: [], recruiters: [] });
  }, []);

  useEffect(() => {
    setAuthFailureHandler(() => {
      setUser(null);
      setData({ jobs: [], applications: [], resumes: [], recruiters: [] });
    });
  }, []);

  const loadDataForUser = useCallback(async (activeUser) => {
    if (!activeUser) {
      setData({ jobs: [], applications: [], resumes: [], recruiters: [] });
      return;
    }
    try {
      const [jobs, applications, resumes, recruiters] = await Promise.all([
        api('jobs/'),
        api('applications/'),
        activeUser.role === 'CANDIDATE' ? api('resumes/') : Promise.resolve([]),
        activeUser.role === 'ADMIN' ? api('admin/recruiters/') : Promise.resolve([]),
      ]);
      setData({ jobs, applications, resumes, recruiters });
      setError('');
    } catch (e) {
      setError(e.message);
    }
  }, []);

  const bootstrap = useCallback(async () => {
    const tokens = getTokens();
    if (!tokens?.access && !tokens?.refresh) {
      setAuthLoading(false);
      return;
    }
    try {
      const me = await api('auth/me/');
      setUser(me);
      await loadDataForUser(me);
    } catch {
      clearSession();
    } finally {
      setAuthLoading(false);
    }
  }, [clearSession, loadDataForUser]);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  const reload = useCallback(async () => {
    if (!user) return;
    await loadDataForUser(user);
  }, [user, loadDataForUser]);

  // Poll only while at least one application is still parsing in the background.
  useEffect(() => {
    if (!user) return undefined;
    const hasPending = data.applications.some((a) => a.parse_status === 'PENDING');
    if (!hasPending) return undefined;
    const timer = setInterval(() => {
      loadDataForUser(user);
    }, 3000);
    return () => clearInterval(timer);
  }, [user, data.applications, loadDataForUser]);

  const login = async (email, password) => {
    const res = await api('auth/login/', 'POST', { email, password }, { auth: false });
    setTokens(res);
    setUser(res.user);
    setError('');
    await loadDataForUser(res.user);
    return res.user;
  };

  const register = async (payload) => {
    const res = await api('auth/register/', 'POST', payload, { auth: false });
    setTokens(res);
    setUser(res.user);
    setError('');
    await loadDataForUser(res.user);
    return res.user;
  };

  const logout = () => {
    clearSession();
    setError('');
  };

  const addJob = async (job) => {
    await api('jobs/', 'POST', job);
    await reload();
  };

  const updateJob = async (id, payload) => {
    await api(`jobs/${id}/`, 'PATCH', payload);
    await reload();
  };

  const uploadResume = async (file) => {
    const formData = new FormData();
    formData.append('file', file);
    const created = await api('resumes/', 'POST', formData);
    await reload();
    return created;
  };

  const addApplication = async (app) => {
    await api('applications/', 'POST', app);
    await reload();
  };

  const setStatus = async (id, status, note = '') => {
    try {
      await api(`applications/${id}/status/`, 'PATCH', note ? { status, note } : { status });
      await reload();
    } catch (e) {
      setError(e.message);
    }
  };

  const withdrawApplication = async (id, note = '') => {
    await api(`applications/${id}/withdraw/`, 'POST', note ? { note } : {});
    await reload();
  };

  const scheduleInterview = async (applicationId, payload) => {
    await api(`applications/${applicationId}/interviews/`, 'POST', payload);
    await reload();
  };

  const updateInterview = async (interviewId, payload) => {
    await api(`interviews/${interviewId}/`, 'PATCH', payload);
    await reload();
  };

  const submitFeedback = async (interviewId, payload) => {
    await api(`interviews/${interviewId}/feedback/`, 'POST', payload);
    await reload();
  };

  const updateParsed = async (id, parsed) => {
    await api(`applications/${id}/parsed/`, 'PATCH', parsed);
    await reload();
  };

  const reparseApplication = async (id) => {
    await api(`applications/${id}/reparse/`, 'POST');
    await reload();
  };

  const rematchApplication = async (id) => {
    await api(`applications/${id}/rematch/`, 'POST');
    await reload();
  };

  const createRecruiter = async (payload) => {
    await api('admin/recruiters/', 'POST', payload);
    await reload();
  };

  const setRecruiterActive = async (id, is_active) => {
    await api(`admin/recruiters/${id}/`, 'PATCH', { is_active });
    await reload();
  };

  return (
    <Ctx.Provider
      value={{
        user,
        authLoading,
        ...data,
        error,
        clearError: () => setError(''),
        login,
        register,
        logout,
        reload,
        addJob,
        updateJob,
        uploadResume,
        addApplication,
        setStatus,
        withdrawApplication,
        scheduleInterview,
        updateInterview,
        submitFeedback,
        updateParsed,
        reparseApplication,
        rematchApplication,
        createRecruiter,
        setRecruiterActive,
      }}
    >
      {error && (
        <div className="alert alert-danger d-flex justify-content-between align-items-center mb-0 rounded-0">
          <span>{error}</span>
          <button type="button" className="btn-close" aria-label="Close" onClick={() => setError('')} />
        </div>
      )}
      {children}
    </Ctx.Provider>
  );
}

export const useStore = () => useContext(Ctx);

const STORAGE_KEY = 'hireflow_tokens';
let refreshPromise = null;
let onAuthFailure = () => {};

export function setAuthFailureHandler(handler) {
  onAuthFailure = handler;
}

export function getTokens() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function setTokens(tokens) {
  if (!tokens?.access) return;
  localStorage.setItem(STORAGE_KEY, JSON.stringify({
    access: tokens.access,
    refresh: tokens.refresh ?? getTokens()?.refresh ?? null,
  }));
}

export function clearTokens() {
  localStorage.removeItem(STORAGE_KEY);
}

function formatError(data, fallback) {
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data === 'object') {
    const messages = Object.entries(data).map(([k, v]) => {
      const text = Array.isArray(v) ? v.join(' ') : String(v);
      return k === 'non_field_errors' ? text : `${k}: ${text}`;
    });
    if (messages.length) return messages.join(' | ');
  }
  return fallback;
}

async function refreshAccessToken() {
  const tokens = getTokens();
  if (!tokens?.refresh) return null;
  if (!refreshPromise) {
    refreshPromise = fetch('/api/auth/refresh/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh: tokens.refresh }),
    })
      .then(async (res) => {
        if (!res.ok) return null;
        const data = await res.json().catch(() => null);
        if (!data?.access) return null;
        setTokens({ access: data.access, refresh: data.refresh ?? tokens.refresh });
        return data.access;
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

export async function api(path, method = 'GET', body = undefined, { auth = true, retry = true } = {}) {
  const isFormData = body instanceof FormData;
  const headers = isFormData ? {} : { 'Content-Type': 'application/json' };
  const tokens = getTokens();
  if (auth && tokens?.access) {
    headers.Authorization = `Bearer ${tokens.access}`;
  }

  const res = await fetch(`/api/${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
  });

  if (res.status === 401 && auth && retry && tokens?.refresh) {
    const newAccess = await refreshAccessToken();
    if (newAccess) {
      return api(path, method, body, { auth, retry: false });
    }
    clearTokens();
    onAuthFailure();
    throw new Error('Your session expired. Please log in again.');
  }

  if (res.status === 401 && auth) {
    clearTokens();
    onAuthFailure();
  }

  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(formatError(data, 'Request failed. Check the details and that the backend is running.'));
  }
  return data;
}

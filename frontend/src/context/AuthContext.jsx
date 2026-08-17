import { createContext, useContext, useEffect, useMemo, useState } from 'react';

const API = 'http://127.0.0.1:8000/api';
const AuthContext = createContext(null);
const browserFetch = window.fetch.bind(window);
window.fetch = (input, options = {}) => {
  const url = typeof input === 'string' ? input : input.url;
  const token = localStorage.getItem('caregrid_access_token');
  if (url?.includes('/api/') && token && !options.headers?.Authorization) {
    return browserFetch(input, { ...options, headers: { ...(options.headers || {}), Authorization: `Bearer ${token}` } });
  }
  return browserFetch(input, options);
};

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem('caregrid_access_token'));
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(Boolean(token));

  const logout = async () => {
    if (token) await fetch(`${API}/auth/logout`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
    localStorage.removeItem('caregrid_access_token');
    setToken(null); setUser(null);
  };

  const authFetch = async (url, options = {}) => {
    const headers = { ...(options.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) };
    const response = await fetch(url, { ...options, headers });
    if (response.status === 401) { await logout(); throw new Error('Your session has expired. Please sign in again.'); }
    return response;
  };

  useEffect(() => {
    if (!token) { setLoading(false); return; }
    fetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then((response) => response.ok ? response.json() : Promise.reject())
      .then((data) => setUser(data.user)).catch(() => logout()).finally(() => setLoading(false));
  }, []);

  const login = async (email, password, role) => {
    const response = await fetch(`${API}/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password, role }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Unable to sign in.');
    localStorage.setItem('caregrid_access_token', data.access_token); setToken(data.access_token); setUser(data.user); return data.user;
  };

  const value = useMemo(() => ({ user, token, loading, login, logout, authFetch }), [user, token, loading]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() { return useContext(AuthContext); }

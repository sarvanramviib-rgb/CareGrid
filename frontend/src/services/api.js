const API_BASE = 'http://127.0.0.1:8000/api';

async function simulationRequest(action, payload) {
  const response = await fetch(`${API_BASE}/simulation/${action}`, {
    method: 'POST',
    headers: { ...(payload ? { 'Content-Type': 'application/json' } : {}), ...(localStorage.getItem('caregrid_access_token') ? { Authorization: `Bearer ${localStorage.getItem('caregrid_access_token')}` } : {}) },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || 'CareGrid simulation request failed.');
  return data;
}

export const simulationApi = {
  start: () => simulationRequest('start'),
  pause: () => simulationRequest('pause'),
  next: () => simulationRequest('next'),
  review: (action, reason) => simulationRequest('review', { action, ...(reason ? { reason } : {}) }),
  reset: () => simulationRequest('reset'),
};

function authedHeaders(extra) {
  const token = localStorage.getItem('caregrid_access_token');
  return { ...(extra || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) };
}

export const notificationsApi = {
  list: async (unreadOnly = false) => {
    const response = await fetch(`${API_BASE}/notifications?unread_only=${unreadOnly}`, { headers: authedHeaders() });
    if (!response.ok) throw new Error('Unable to load notifications.');
    return response.json();
  },
  markRead: async (id) => {
    const response = await fetch(`${API_BASE}/notifications/${id}/read`, { method: 'POST', headers: authedHeaders() });
    if (!response.ok) throw new Error('Unable to mark notification as read.');
    return response.json();
  },
  markAllRead: async () => {
    const response = await fetch(`${API_BASE}/notifications/read-all`, { method: 'POST', headers: authedHeaders() });
    if (!response.ok) throw new Error('Unable to mark notifications as read.');
    return response.json();
  },
};

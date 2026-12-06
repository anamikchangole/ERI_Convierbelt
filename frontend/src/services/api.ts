const API_BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '');

export function apiUrl(path: string): string {
  return `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

export function getLiveWsUrl(): string {
  if (import.meta.env.VITE_WS_URL) {
    return import.meta.env.VITE_WS_URL;
  }
  if (/^https?:\/\//i.test(API_BASE)) {
    const url = new URL(API_BASE);
    const wsProto = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${wsProto}//${url.host}/ws/live`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${window.location.host}/ws/live`;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(path), {
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getState: () => request<any>('/state'),
  listPorts: () => request<any>('/hardware/ports'),
  connectSerial: (port: string, baud_rate = 115200) =>
    request<any>('/hardware/connect', {
      method: 'POST',
      body: JSON.stringify({ port, baud_rate }),
    }),
  disconnectSerial: () =>
    request<any>('/hardware/disconnect', { method: 'POST' }),

  sendCommand: (payload: {
    cmd: string;
    target_rpm?: number;
    mode: string;
    auth_token?: string;
    seq?: number;
    hmac_signature?: string;
    session_id?: string;
  }) =>
    request<any>('/control/command', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getTelemetryHistory: (minutes = 15, limit = 200, sourceMode?: string) => {
    const params = new URLSearchParams({
      minutes: String(minutes),
      limit: String(limit),
    });
    if (sourceMode) params.set('source_mode', sourceMode);
    return request<any>(`/telemetry/history?${params.toString()}`);
  },

  labelObservation: (reading_id: number, label: string, run_id?: string) =>
    request<any>('/telemetry/label', {
      method: 'POST',
      body: JSON.stringify({ reading_id, label, run_id }),
    }),

  listIncidents: (params: Record<string, string | number | undefined>) => {
    const sp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== '') sp.set(k, String(v));
    });
    return request<any>(`/incidents?${sp.toString()}`);
  },

  resolveIncident: (incidentId: string, resolution_status: string, resolution_notes: string) =>
    request<any>(`/incidents/${incidentId}/resolve`, {
      method: 'PATCH',
      body: JSON.stringify({ resolution_status, resolution_notes }),
    }),

  generateReport: (incidentId: string, fmt: string) =>
    request<any>(`/reports/generate/${incidentId}?fmt=${fmt}`, { method: 'POST' }),

  listReports: () => request<any>('/reports'),

  listSecurityEvents: (classification?: string) =>
    request<any>(`/security/events${classification ? `?classification=${classification}` : ''}`),

  listCommandLogs: () => request<any>('/commands/logs'),

  getMlMetrics: () => request<any>('/ml/metrics'),
  retrainMl: (forceRegenerate = false) =>
    request<any>(`/ml/train?force_regenerate=${forceRegenerate}`, { method: 'POST' }),
  resetAllReadings: () =>
    request<any>('/system/reset-all', { method: 'POST' }),

  getCalibration: () => request<any>('/calibration'),
  updateCalibration: (payload: Record<string, any>) =>
    request<any>('/calibration', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  getSimStatus: () => request<any>('/simulation/status'),
  startSim: (scenario: string, subtype: string, params: Record<string, any>) =>
    request<any>('/simulation/start', {
      method: 'POST',
      body: JSON.stringify({ scenario, subtype, params }),
    }),
  updateSim: (scenario: string, subtype: string, params: Record<string, any>) =>
    request<any>('/simulation/update', {
      method: 'POST',
      body: JSON.stringify({ scenario, subtype, params }),
    }),
  stopSim: () => request<any>('/simulation/stop', { method: 'POST' }),
  stepSim: () => request<any>('/simulation/step', { method: 'POST' }),
};

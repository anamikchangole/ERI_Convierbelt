const API_BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '');
const AUTH_TOKEN_KEY = 'cg_auth_token';
const AUTH_USER_KEY = 'cg_auth_user';

export function getAuthToken(): string | null {
  try {
    return localStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function getAuthUser(): string | null {
  try {
    return localStorage.getItem(AUTH_USER_KEY);
  } catch {
    return null;
  }
}

export function setAuthSession(token: string, username: string): void {
  try {
    localStorage.setItem(AUTH_TOKEN_KEY, token);
    localStorage.setItem(AUTH_USER_KEY, username);
  } catch {
    // ignore storage errors
  }
}

export function clearAuthSession(): void {
  try {
    localStorage.removeItem(AUTH_TOKEN_KEY);
    localStorage.removeItem(AUTH_USER_KEY);
  } catch {
    // ignore storage errors
  }
}

export function apiUrl(path: string): string {
  return `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

export function authDownloadUrl(path: string): string {
  const base = apiUrl(path);
  const token = getAuthToken();
  if (!token) return base;
  const sep = base.includes('?') ? '&' : '?';
  return `${base}${sep}token=${encodeURIComponent(token)}`;
}

export function getLiveWsUrl(): string {
  const token = getAuthToken();
  const suffix = token ? `?token=${encodeURIComponent(token)}` : '';
  if (import.meta.env.VITE_WS_URL) {
    return `${import.meta.env.VITE_WS_URL}${suffix}`;
  }
  if (/^https?:\/\//i.test(API_BASE)) {
    const url = new URL(API_BASE);
    const wsProto = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${wsProto}//${url.host}/ws/live${suffix}`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${window.location.host}/ws/live${suffix}`;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const token = getAuthToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((options?.headers as Record<string, string>) || {}),
  };
  if (token && !headers.Authorization) {
    headers.Authorization = `Bearer ${token}`;
  }

  const res = await fetch(apiUrl(path), {
    ...options,
    headers,
  });

  if (!res.ok) {
    if (res.status === 401 && path !== '/auth/login') {
      clearAuthSession();
      window.dispatchEvent(new Event('cg-auth-expired'));
    }
    const text = await res.text();
    let message = text || `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(text);
      if (parsed?.detail) message = String(parsed.detail);
    } catch {
      // keep raw text
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  login: (username: string, password: string) =>
    request<{ token: string; username: string; role: string; expires_at: number }>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  verifySession: () =>
    request<{ authenticated: boolean; username: string; role: string; expires_at: number }>('/auth/verify'),
  getState: () => request<any>('/state'),
  listPorts: () => request<any>('/hardware/ports'),
  connectSerial: (port: string, baud_rate = 115200) =>
    request<any>('/hardware/connect', {
      method: 'POST',
      body: JSON.stringify({ port, baud_rate }),
    }),
  disconnectSerial: () =>
    request<any>('/hardware/disconnect', { method: 'POST' }),
  armHardware: (armed: boolean) =>
    request<any>('/hardware/arm', {
      method: 'POST',
      body: JSON.stringify({ armed }),
    }),
  setOperatingMode: (operating_mode: 'STANDALONE' | 'WEBSITE_CONTROLLED') =>
    request<any>('/hardware/mode', {
      method: 'POST',
      body: JSON.stringify({ operating_mode }),
    }),
  runOutputDiagnostic: (mode: 'DIGITAL_FULL' | 'PWM', duration_ms = 2500) =>
    request<any>('/hardware/output-diagnostic', {
      method: 'POST',
      body: JSON.stringify({ mode, duration_ms }),
    }),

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
  startSim: (
    scenario: string,
    subtype: string,
    params: Record<string, any>,
    options?: { mode?: 'SIMULATION' | 'HARDWARE_DEMO'; arm_hardware?: boolean; scenario_run_id?: string }
  ) =>
    request<any>('/simulation/start', {
      method: 'POST',
      body: JSON.stringify({
        scenario,
        subtype,
        params,
        mode: options?.mode || 'SIMULATION',
        arm_hardware: options?.arm_hardware ?? false,
        scenario_run_id: options?.scenario_run_id,
      }),
    }),
  updateSim: (scenario: string, subtype: string, params: Record<string, any>, mode: 'SIMULATION' | 'HARDWARE_DEMO' = 'SIMULATION') =>
    request<any>('/simulation/update', {
      method: 'POST',
      body: JSON.stringify({ scenario, subtype, params, mode }),
    }),
  stopSim: (mode?: 'SIMULATION' | 'HARDWARE_DEMO') =>
    request<any>('/simulation/stop', {
      method: 'POST',
      body: mode ? JSON.stringify({ mode }) : undefined,
    }),
  stepSim: () => request<any>('/simulation/step', { method: 'POST' }),
  simulatorAction: (action: 'NORMAL' | 'MECHANICAL_FAULT' | 'MARK_FIXED', mode: 'SIMULATION' | 'HARDWARE_DEMO' = 'SIMULATION') =>
    request<any>('/simulator/action', {
      method: 'POST',
      body: JSON.stringify({ action, mode }),
    }),
};

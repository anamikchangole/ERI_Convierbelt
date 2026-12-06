import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { TopStatusBar } from './components/TopStatusBar';
import { useLiveStream } from './hooks/useLiveStream';
import { usePreferences } from './hooks/usePreferences';
import { ConveyorControlPage } from './pages/ConveyorControlPage';
import { CybersecurityPage } from './pages/CybersecurityPage';
import { IncidentHistoryPage } from './pages/IncidentHistoryPage';
import { LoginPage } from './pages/LoginPage';
import { LiveMonitoringPage } from './pages/LiveMonitoringPage';
import { MechanicalDiagnosticsPage } from './pages/MechanicalDiagnosticsPage';
import { OverviewPage } from './pages/OverviewPage';
import { ReportsPage } from './pages/ReportsPage';
import { SensorHealthPage } from './pages/SensorHealthPage';
import { SettingsPage } from './pages/SettingsPage';
import { SimulatorPage } from './pages/SimulatorPage';
import { XaiAnalysisPage } from './pages/XaiAnalysisPage';
import {
  api,
  clearAuthSession,
  getAuthToken,
  getAuthUser,
  setAuthSession,
} from './services/api';
import { NavTab } from './types/conveyor';

function playFaultChime() {
  try {
    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(740, ctx.currentTime);
    osc.frequency.setValueAtTime(520, ctx.currentTime + 0.14);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.36);
  } catch {
    // ignore browser autoplay restrictions
  }
}

function AuthenticatedDashboard({
  username,
  onLogout,
}: {
  username: string;
  onLogout: () => void;
}) {
  const { prefs } = usePreferences();
  const [activeTab, setActiveTab] = useState<NavTab>('overview');
  const [toast, setToast] = useState<{ title: string; detail: string } | null>(null);
  const { liveState, history, wsConnected, simStatus, mlMetadata, counts, refreshState } = useLiveStream(
    prefs.chartBufferSize
  );
  const prevFaultIdRef = useRef<string | null>(null);

  // Trigger optional audible alarm & toast notification on new active incident
  useEffect(() => {
    const inc = liveState?.active_incident;
    if (inc && inc.incident_id !== prevFaultIdRef.current) {
      prevFaultIdRef.current = inc.incident_id;
      if (prefs.audibleAlerts) playFaultChime();
      if (prefs.toastNotifications) {
        setToast({
          title: `${inc.category}: ${inc.probable_subtype}`,
          detail: `Incident ${inc.incident_id} (${inc.severity})`,
        });
      }
    } else if (!inc) {
      prevFaultIdRef.current = null;
    }
  }, [liveState?.active_incident?.incident_id, prefs.audibleAlerts, prefs.toastNotifications]);

  const simActive = Boolean(simStatus?.active);

  const handleQuickStop = async () => {
    await api.sendCommand({
      cmd: 'STOP_MOTOR',
      mode: simActive ? 'SIMULATION' : 'HARDWARE',
    });
    refreshState();
  };

  return (
    <div className="flex min-h-screen bg-[#F5F6FA] dark:bg-black text-[#18181B] dark:text-zinc-100">
      <Sidebar
        activeTab={activeTab}
        onSelect={setActiveTab}
        openIncidents={counts?.open_incidents || 0}
        simActive={simActive}
      />

      <div className="flex-1 flex flex-col min-w-0">
        <TopStatusBar
          activeTab={activeTab}
          liveState={liveState}
          wsConnected={wsConnected}
          simActive={simActive}
          username={username}
          onQuickStop={handleQuickStop}
          onNavigate={setActiveTab}
          onLogout={onLogout}
        />

        {toast && (
          <div className="mx-6 mt-3 px-4 py-2.5 bg-rose-600 text-white rounded-2xl shadow-md flex items-center justify-between text-xs">
            <div className="flex items-center gap-2.5">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span className="font-semibold">{toast.title}</span>
              <span className="opacity-85">{toast.detail}</span>
            </div>
            <button onClick={() => setToast(null)} className="hover:opacity-75">
              <X className="w-4 h-4" />
            </button>
          </div>
        )}

        <main className="flex-1 px-6 py-4 max-w-[1480px] w-full mx-auto overflow-y-auto">
          {activeTab === 'overview' && (
            <OverviewPage
              liveState={liveState}
              history={history}
              mlMetadata={mlMetadata}
              counts={counts}
              onNavigate={setActiveTab}
            />
          )}
          {activeTab === 'live' && <LiveMonitoringPage liveHistory={history} />}
          {activeTab === 'control' && (
            <ConveyorControlPage liveState={liveState} simActive={simActive} onRefresh={refreshState} />
          )}
          {activeTab === 'sensors' && <SensorHealthPage liveState={liveState} />}
          {activeTab === 'mechanical' && <MechanicalDiagnosticsPage liveState={liveState} />}
          {activeTab === 'cybersecurity' && <CybersecurityPage liveState={liveState} />}
          {activeTab === 'xai' && (
            <XaiAnalysisPage liveState={liveState} mlMetadata={mlMetadata} onRefresh={refreshState} />
          )}
          {activeTab === 'simulator' && <SimulatorPage simStatus={simStatus} onRefresh={refreshState} />}
          {activeTab === 'incidents' && <IncidentHistoryPage />}
          {activeTab === 'reports' && <ReportsPage />}
          {activeTab === 'settings' && <SettingsPage />}
        </main>
      </div>
    </div>
  );
}

export function App() {
  const [authStatus, setAuthStatus] = useState<'checking' | 'unauthenticated' | 'authenticated'>(() =>
    getAuthToken() ? 'checking' : 'unauthenticated'
  );
  const [username, setUsername] = useState<string>(() => getAuthUser() || 'admin');

  useEffect(() => {
    const handleExpired = () => {
      clearAuthSession();
      setAuthStatus('unauthenticated');
    };
    window.addEventListener('cg-auth-expired', handleExpired);

    const token = getAuthToken();
    if (token) {
      api
        .verifySession()
        .then((res) => {
          setUsername(res.username || 'admin');
          setAuthStatus('authenticated');
        })
        .catch(() => {
          clearAuthSession();
          setAuthStatus('unauthenticated');
        });
    }

    return () => window.removeEventListener('cg-auth-expired', handleExpired);
  }, []);

  const handleLoginSuccess = (token: string, user: string) => {
    setAuthSession(token, user);
    setUsername(user);
    setAuthStatus('authenticated');
  };

  const handleLogout = () => {
    clearAuthSession();
    setAuthStatus('unauthenticated');
  };

  if (authStatus === 'checking') {
    return (
      <div className="min-h-screen bg-[#F5F6FA] dark:bg-black text-slate-600 dark:text-zinc-300 flex items-center justify-center text-sm font-medium">
        Verifying operator session…
      </div>
    );
  }

  if (authStatus === 'unauthenticated') {
    return <LoginPage onLoginSuccess={handleLoginSuccess} />;
  }

  return <AuthenticatedDashboard username={username} onLogout={handleLogout} />;
}

export default App;

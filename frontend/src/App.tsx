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
  const { liveState, history, wsConnected, simStatus, hardwareDemo, mlMetadata, counts, refreshState } = useLiveStream(
    prefs.chartBufferSize
  );
  const prevFaultIdRef = useRef<string | null>(null);
  const prevSyncedIdRef = useRef<string | null>(null);

  // Trigger optional audible alarm & toast notification on new active or synced offline incident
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

  useEffect(() => {
    const synced = liveState?.last_synced_incident;
    if (synced && synced.incident_id !== prevSyncedIdRef.current) {
      prevSyncedIdRef.current = synced.incident_id;
      refreshState();
      if (prefs.toastNotifications) {
        setToast({
          title: `Offline Fault Synced (${synced.category})`,
          detail: `${synced.probable_subtype} · ${synced.incident_id}`,
        });
      }
    }
  }, [liveState?.last_synced_incident?.incident_id, prefs.toastNotifications]);

  const simActive = Boolean(simStatus?.active);
  const hwDemoActive = Boolean(hardwareDemo?.active || (hardwareDemo?.demo_state && hardwareDemo.demo_state !== 'IDLE'));
  const persistentWarning =
    liveState && liveState.operational_state !== 'NORMAL'
      ? {
          state: liveState.operational_state,
          systemState: liveState.system_state || liveState.telemetry?.system_state || 'STOPPED',
          incidentId: liveState.active_incident?.incident_id || hardwareDemo?.active_incident_id || null,
          subtype:
            liveState.active_incident?.probable_subtype ||
            liveState.mechanical_diagnosis?.fault_subtype ||
            liveState.security_verdict?.attack_type ||
            liveState.operational_state,
          isDemo: Boolean(liveState.simulated_evidence || hardwareDemo?.mode === 'HARDWARE_DEMO'),
          genuineFault: Boolean(liveState.genuine_fault_active),
        }
      : null;

  const handleQuickStop = async () => {
    if (hardwareDemo?.mode === 'HARDWARE_DEMO') {
      await api.stopSim('HARDWARE_DEMO');
    } else {
      await api.sendCommand({
        cmd: 'STOP_MOTOR',
        mode: simActive ? 'SIMULATION' : 'HARDWARE',
      });
    }
    refreshState();
  };

  const handleResolveBannerIncident = async () => {
    if (!persistentWarning?.incidentId) return;
    if (hardwareDemo?.mode === 'HARDWARE_DEMO') {
      await api.resolveIncident(
        persistentWarning.incidentId,
        'RESOLVED',
        'Resolved by operator via persistent alert banner.'
      );
    } else {
      await api.simulatorAction('MARK_FIXED', simActive ? 'SIMULATION' : 'HARDWARE_DEMO');
    }
    refreshState();
  };

  return (
    <div className="flex min-h-screen bg-[#F5F6FA] dark:bg-black text-[#18181B] dark:text-zinc-100">
      <Sidebar
        activeTab={activeTab}
        onSelect={setActiveTab}
        openIncidents={counts?.open_incidents || 0}
        simActive={simActive || hwDemoActive}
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

        {persistentWarning && (
          <div className="mx-6 mt-3 px-4 py-3 bg-rose-50 dark:bg-rose-950/60 border border-rose-300 dark:border-rose-600/50 text-rose-950 dark:text-rose-100 rounded-2xl shadow-sm flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0 mt-0.5" />
              <div>
                <div className="font-bold flex flex-wrap items-center gap-2">
                  <span>ACTIVE {persistentWarning.state.replace('_', ' ')}: {persistentWarning.subtype}</span>
                  <span className="pill-red">{persistentWarning.systemState}</span>
                  {persistentWarning.genuineFault && <span className="pill-amber">GENUINE HARDWARE FAULT</span>}
                  {persistentWarning.isDemo && !persistentWarning.genuineFault && (
                    <span className="pill-indigo">HARDWARE DEMO</span>
                  )}
                </div>
                {hardwareDemo?.mode === 'HARDWARE_DEMO' && (
                  <div className="text-[11px] opacity-85 mt-0.5">
                    Recovery Checklist: Stop Simulation ({hardwareDemo.simulation_stopped ? 'Done' : 'Pending'}) · Resolve Incident ({hardwareDemo.incident_resolved ? 'Done' : 'Pending'})
                  </div>
                )}
              </div>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              {hardwareDemo?.mode === 'HARDWARE_DEMO' && !hardwareDemo.simulation_stopped && (
                <button
                  onClick={handleQuickStop}
                  className="px-3 py-1.5 bg-amber-600 hover:bg-amber-500 text-white rounded-full font-semibold"
                >
                  Stop Simulation
                </button>
              )}
              {persistentWarning.incidentId && !(hardwareDemo?.mode === 'HARDWARE_DEMO' && hardwareDemo.incident_resolved) && (
                <button
                  onClick={handleResolveBannerIncident}
                  className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded-full font-semibold"
                >
                  Mark Fixed
                </button>
              )}
            </div>
          </div>
        )}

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
          {activeTab === 'simulator' && (
            <SimulatorPage
              simStatus={simStatus}
              hardwareDemo={hardwareDemo}
              liveState={liveState}
              onRefresh={refreshState}
            />
          )}
          {activeTab === 'incidents' && <IncidentHistoryPage onRefresh={refreshState} />}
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

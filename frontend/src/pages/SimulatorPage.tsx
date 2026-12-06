import React, { useEffect, useState } from 'react';
import { CheckCircle2, Cpu, FlaskConical, Play, ShieldAlert, ShieldCheck, Square, StepForward } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api } from '../services/api';
import { HardwareDemoStatus, LiveState } from '../types/conveyor';

interface SimulatorPageProps {
  simStatus: any;
  hardwareDemo: HardwareDemoStatus | null;
  liveState: LiveState | null;
  onRefresh: () => void;
}

export const SimulatorPage: React.FC<SimulatorPageProps> = ({
  simStatus,
  hardwareDemo,
  liveState,
  onRefresh,
}) => {
  const catalog = simStatus?.catalog || {
    NORMAL: { label: 'Normal Operation', subtypes: [{ id: 'nominal_run', label: 'Nominal Conveyor Run' }] },
    MECHANICAL_FAULT: {
      label: 'Mechanical Fault',
      subtypes: [
        { id: 'overspeed_above_50', label: 'Overspeed Fault (Gradual Ramp > 50 RPM)' },
        { id: 'motor_overload', label: 'Motor Overload' },
        { id: 'motor_stall', label: 'Motor Stall' },
        { id: 'conveyor_blockage', label: 'Conveyor Blockage' },
        { id: 'bearing_wear', label: 'Suspected Bearing Problems' },
        { id: 'motor_imbalance', label: 'Suspected Motor Imbalance' },
        { id: 'motor_overheating', label: 'Motor Overheating' },
        { id: 'mechanical_friction', label: 'Excessive Mechanical Friction' },
      ],
    },
    SENSOR_FAULT: {
      label: 'Sensor Fault',
      subtypes: [
        { id: 'ds18b20_2_disconnected', label: 'DS18B20 Sensor 2 Failure (Demo)' },
        { id: 'ds18b20_disconnected', label: 'DS18B20 Disconnected / 85°C Reset' },
        { id: 'mpu6500_disconnected', label: 'MPU6500 Disconnected / Zero Vector' },
        { id: 'a3144_missing_pulses', label: 'A3144 Hall Missing Pulses' },
      ],
    },
    CYBERATTACK: {
      label: 'Cyberattack',
      subtypes: [
        { id: 'unauthorized_command', label: 'Unauthorized Command Validation Probe' },
        { id: 'command_manipulation', label: 'Command Manipulation' },
        { id: 'false_data_injection', label: 'False Data Injection (FDI)' },
        { id: 'replay_attempt', label: 'Replay Attempt' },
        { id: 'dos_flood', label: 'Abnormal Comm Rate (DoS)' },
        { id: 'heartbeat_loss', label: 'Heartbeat Loss' },
      ],
    },
  };

  const [mode, setMode] = useState<'SIMULATION' | 'HARDWARE_DEMO'>(
    hardwareDemo?.mode === 'HARDWARE_DEMO' ? 'HARDWARE_DEMO' : 'SIMULATION'
  );
  const [scenario, setScenario] = useState<string>('NORMAL');
  const [subtype, setSubtype] = useState<string>('nominal_run');
  const [cmdRpm, setCmdRpm] = useState(35);
  const [loadFactor, setLoadFactor] = useState(1.0);
  const [ambientTemp, setAmbientTemp] = useState(30);
  const [vibMult, setVibMult] = useState(1.0);
  const [actionMsg, setActionMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [countdownMs, setCountdownMs] = useState<number>(hardwareDemo?.remaining_ms ?? 0);

  useEffect(() => {
    setCountdownMs(hardwareDemo?.remaining_ms ?? 0);
  }, [hardwareDemo?.remaining_ms, hardwareDemo?.demo_state]);

  useEffect(() => {
    if (hardwareDemo?.demo_state !== 'DEMO_ACTIVE' || countdownMs <= 0) return;
    const id = window.setInterval(() => {
      setCountdownMs((prev) => Math.max(0, prev - 200));
    }, 200);
    return () => clearInterval(id);
  }, [hardwareDemo?.demo_state]);

  useEffect(() => {
    if (catalog[scenario]?.subtypes?.length) {
      const valid = catalog[scenario].subtypes.some((s: any) => s.id === subtype);
      if (!valid) {
        setSubtype(catalog[scenario].subtypes[0].id);
      }
    }
  }, [scenario]);

  const paramsPayload = {
    commanded_rpm: cmdRpm,
    load_factor: loadFactor,
    ambient_temp_c: ambientTemp,
    vibration_multiplier: vibMult,
  };

  const hwConnected = Boolean(liveState?.hardware_connection?.connected || hardwareDemo?.hardware_connected);
  const wifiConnected = Boolean((liveState as any)?.hardware_connection?.wifi_connected || hardwareDemo?.wifi_connected);
  const hwReachable = hwConnected || wifiConnected;
  const opMode = (liveState?.operating_mode || liveState?.telemetry?.operating_mode || hardwareDemo?.operating_mode || 'STANDALONE').toUpperCase();
  const hwArmed = Boolean(liveState?.hardware_armed ?? hardwareDemo?.hardware_armed);
  const hwDemoActiveOrLatched =
    hardwareDemo?.mode === 'HARDWARE_DEMO' &&
    ['NORMAL_CONTINUOUS', 'DEMO_ACTIVE', 'FAULT_LATCHED', 'STOPPED_PENDING_RESET'].includes(
      hardwareDemo?.demo_state || ''
    );
  const genuineFaultActive = Boolean(liveState?.genuine_fault_active);
  const hasActiveFaultOrIncident = Boolean(
    liveState?.active_incident ||
    (liveState?.operational_state && liveState.operational_state !== 'NORMAL') ||
    liveState?.telemetry?.fault_latched
  );

  const handleQuickAction = async (action: 'NORMAL' | 'MECHANICAL_FAULT' | 'MARK_FIXED') => {
    setBusyAction(action);
    try {
      if (action === 'NORMAL') {
        setScenario('NORMAL');
        setSubtype('nominal_run');
      } else if (action === 'MECHANICAL_FAULT') {
        setScenario('MECHANICAL_FAULT');
        setSubtype('overspeed_above_50');
      }
      const res = await api.simulatorAction(action, mode);
      setActionMsg({
        ok: res.accepted !== false,
        text: res.detail || `${action} triggered (${mode}).`,
      });
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    } finally {
      setBusyAction(null);
    }
  };

  const handleModeSwitch = async (nextMode: 'STANDALONE' | 'WEBSITE_CONTROLLED') => {
    try {
      const res = await api.setOperatingMode(nextMode);
      setActionMsg({ ok: Boolean(res.accepted), text: res.detail || `Operating mode set to ${nextMode}` });
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleArm = async (armed: boolean) => {
    try {
      const res = await api.armHardware(armed);
      setActionMsg({ ok: Boolean(res.accepted), text: res.detail || (armed ? 'Hardware Armed' : 'Hardware Disarmed') });
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleStart = async () => {
    try {
      if (mode === 'HARDWARE_DEMO') {
        const res = await api.startSim(scenario, subtype, paramsPayload, {
          mode: 'HARDWARE_DEMO',
          arm_hardware: false,
        });
        setActionMsg({
          ok: Boolean(res.accepted),
          text: res.detail || `HARDWARE_DEMO ${scenario} accepted (${res.scenario_run_id})`,
        });
      } else {
        await api.startSim(scenario, subtype, paramsPayload, { mode: 'SIMULATION' });
        setActionMsg({ ok: true, text: `Software Simulation started (${scenario})` });
      }
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleUpdate = async (newScenario = scenario, newSubtype = subtype) => {
    if (mode === 'HARDWARE_DEMO') return;
    await api.updateSim(newScenario, newSubtype, paramsPayload, 'SIMULATION');
    onRefresh();
  };

  const handleStop = async () => {
    try {
      const res = await api.stopSim(mode);
      setActionMsg({
        ok: res.accepted !== false,
        text: res.detail || (mode === 'HARDWARE_DEMO' ? 'Hardware demo stopped.' : 'Simulator stopped.'),
      });
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleResolveActiveIncident = async () => {
    const incId = hardwareDemo?.active_incident_id || liveState?.active_incident?.incident_id;
    if (!incId) return;
    try {
      const res = await api.resolveIncident(incId, 'RESOLVED', 'Resolved via Simulator recovery flow.');
      const rec = res.hardware_demo_recovery;
      setActionMsg({
        ok: true,
        text: rec?.detail || `Incident ${incId} resolved.`,
      });
      onRefresh();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleStep = async () => {
    await api.updateSim(scenario, subtype, paramsPayload, 'SIMULATION');
    await api.stepSim();
    onRefresh();
  };

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Scenario Simulator &amp; Physical Hardware Demo"
        useText="Choose between isolated software simulation (no physical motor motion) or explicitly armed Hardware Demo mode to test Normal Operation, Mechanical Fault, Sensor Fault (DS18B20 Sensor 2), and Cyberattack on the real ESP32."
        workingText="In Practice Simulator mode, hardware stays untouched. In Hardware Demo mode, normal continuous running or a safe 4-second hardware demonstration runs under ESP32 safety supervision and requires both Stop Simulation AND Resolve Incident for safe recovery."
      />

      {/* Mode Switcher */}
      <div className="scada-card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => setMode('SIMULATION')}
            disabled={hwDemoActiveOrLatched}
            className={`px-4 py-2 text-xs font-semibold rounded-xl border inline-flex items-center gap-2 transition-colors disabled:opacity-50 ${
              mode === 'SIMULATION'
                ? 'bg-[#4F39F6] border-[#4F39F6] text-white'
                : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-200'
            }`}
          >
            <FlaskConical className="w-3.5 h-3.5" /> Practice Simulator (Software Only)
          </button>
          <button
            onClick={() => setMode('HARDWARE_DEMO')}
            className={`px-4 py-2 text-xs font-semibold rounded-xl border inline-flex items-center gap-2 transition-colors ${
              mode === 'HARDWARE_DEMO'
                ? 'bg-slate-900 dark:bg-[#4F39F6] border-slate-900 dark:border-[#4F39F6] text-white'
                : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-200'
            }`}
          >
            <Cpu className="w-3.5 h-3.5" /> Hardware Demo Mode (Live ESP32)
          </button>
        </div>

        <span
          className={
            mode === 'HARDWARE_DEMO'
              ? hwDemoActiveOrLatched
                ? 'pill-red'
                : hwArmed
                ? 'pill-green'
                : 'pill-amber'
              : simStatus?.active
              ? 'pill-amber'
              : 'pill-slate'
          }
        >
          {mode === 'HARDWARE_DEMO'
            ? `HW DEMO: ${hardwareDemo?.demo_state || 'IDLE'}`
            : simStatus?.active
            ? 'SIMULATOR RUNNING'
            : 'SIMULATOR STOPPED'}
        </span>
      </div>

      {mode === 'HARDWARE_DEMO' && (
        <div className="scada-card p-4 bg-slate-50 dark:bg-zinc-900/70 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className={hwConnected ? 'pill-green' : wifiConnected ? 'pill-indigo' : 'pill-red'}>
                {hwConnected ? 'ESP32 USB CONNECTED' : wifiConnected ? 'ESP32 WIFI CONNECTED' : 'ESP32 DISCONNECTED'}
              </span>
              <span className={opMode === 'WEBSITE_CONTROLLED' ? 'pill-indigo' : 'pill-slate'}>
                MODE: {opMode}
              </span>
              <span className={hardwareDemo?.heartbeat_fresh ? 'pill-green' : 'pill-amber'}>
                Heartbeat {hardwareDemo?.heartbeat_fresh ? 'FRESH' : 'STALE/WAITING'}
              </span>
              <span className={hwArmed ? 'pill-indigo' : 'pill-slate'}>
                {hwArmed ? 'HARDWARE ARMED' : 'DISARMED'}
              </span>
              {hardwareDemo?.demo_state === 'DEMO_ACTIVE' && (
                <span className="pill-amber font-mono">
                  4s TIMER: {(countdownMs / 1000).toFixed(1)}s LEFT
                </span>
              )}
              {genuineFaultActive && (
                <span className="pill-red">GENUINE HARDWARE FAULT OVERRIDE</span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => handleModeSwitch(opMode === 'STANDALONE' ? 'WEBSITE_CONTROLLED' : 'STANDALONE')}
                disabled={!hwConnected || hwDemoActiveOrLatched}
                className="scada-btn-secondary disabled:opacity-40"
              >
                {opMode === 'STANDALONE' ? 'Switch to Website Control' : 'Switch to Standalone'}
              </button>
              <button
                onClick={() => handleArm(!hwArmed)}
                disabled={!hwConnected || opMode !== 'WEBSITE_CONTROLLED' || hwDemoActiveOrLatched}
                className={hwArmed ? 'scada-btn-secondary disabled:opacity-40' : 'scada-btn-primary disabled:opacity-40'}
              >
                {hwArmed ? <ShieldAlert className="w-3.5 h-3.5" /> : <ShieldCheck className="w-3.5 h-3.5" />}
                {hwArmed ? 'Disarm Hardware' : 'Arm Hardware'}
              </button>
            </div>
          </div>

          {hardwareDemo?.mode === 'HARDWARE_DEMO' && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs pt-2 border-t border-slate-200 dark:border-zinc-800">
              <div className="p-2.5 rounded-lg bg-white dark:bg-zinc-950 border border-slate-200/70 dark:border-zinc-800">
                <div className="text-slate-400 text-[11px]">Run ID &amp; Scenario</div>
                <div className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5 truncate">
                  {hardwareDemo.scenario_run_id || '—'} · {hardwareDemo.scenario}
                </div>
              </div>
              <div className="p-2.5 rounded-lg bg-white dark:bg-zinc-950 border border-slate-200/70 dark:border-zinc-800">
                <div className="text-slate-400 text-[11px]">Two-Step Recovery Progress</div>
                <div className="font-semibold text-slate-800 dark:text-zinc-200 mt-0.5 flex flex-wrap gap-2">
                  <span className={hardwareDemo.simulation_stopped ? 'text-emerald-600' : 'text-amber-600'}>
                    1. Stop Sim: {hardwareDemo.simulation_stopped ? 'Done' : 'Pending'}
                  </span>
                  <span>·</span>
                  <span className={hardwareDemo.incident_resolved ? 'text-emerald-600' : 'text-amber-600'}>
                    2. Resolve: {hardwareDemo.incident_resolved ? 'Done' : 'Pending'}
                  </span>
                </div>
              </div>
              <div className="p-2.5 rounded-lg bg-white dark:bg-zinc-950 border border-slate-200/70 dark:border-zinc-800 flex items-center justify-between gap-2">
                <div>
                  <div className="text-slate-400 text-[11px]">ESP32 ACK Status</div>
                  <div className="font-mono text-slate-800 dark:text-zinc-200 mt-0.5">
                    {hardwareDemo.last_ack?.status || '—'}
                  </div>
                </div>
                {(hardwareDemo.active_incident_id || liveState?.active_incident?.incident_id) && !hardwareDemo.incident_resolved && (
                  <button
                    onClick={handleResolveActiveIncident}
                    className="px-2.5 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg font-semibold inline-flex items-center gap-1"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" /> Resolve Incident
                  </button>
                )}
              </div>
            </div>
          )}

          {hardwareDemo?.last_recovery_error && (
            <div className="text-xs text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-500/15 border border-rose-200 dark:border-rose-500/30 px-3 py-2 rounded-lg">
              {hardwareDemo.last_recovery_error}
            </div>
          )}
        </div>
      )}

      {actionMsg && (
        <div
          className={`text-xs px-4 py-2.5 rounded-xl border ${
            actionMsg.ok
              ? 'bg-indigo-50 dark:bg-indigo-500/15 border-indigo-200 dark:border-indigo-500/30 text-indigo-800 dark:text-indigo-200'
              : 'bg-rose-50 dark:bg-rose-500/15 border-rose-200 dark:border-rose-500/30 text-rose-800 dark:text-rose-200'
          }`}
        >
          {actionMsg.text}
        </div>
      )}

      {/* One-Click Normal / Mechanical Fault (>50 RPM) / Mark Fixed Workflow */}
      <div className="scada-card p-5 space-y-3 border-l-4 border-l-[#4F39F6]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Quick Scenario Control ({mode === 'HARDWARE_DEMO' ? 'Live ESP32 over Wi-Fi / USB' : 'Practice Simulator'})
            </h2>
            <p className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">
              Normal loops smoothly at 30–40 RPM. Mechanical Fault gradually ramps past 50 RPM, logs to Problem History with a PDF Report, and Mark Fixed restores Normal operation.
            </p>
          </div>
          <div className="flex items-center gap-2 text-xs font-mono">
            <span className="pill-slate">
              Actual: {(liveState?.telemetry?.actual_rpm ?? 0).toFixed(1)} RPM
            </span>
            <span className="pill-slate">
              Target: {(liveState?.telemetry?.commanded_rpm ?? 0).toFixed(1)} RPM
            </span>
            <span className={liveState?.operational_state === 'NORMAL' || !liveState ? 'pill-green' : 'pill-red'}>
              {liveState?.operational_state || 'NORMAL'}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            onClick={() => handleQuickAction('NORMAL')}
            disabled={busyAction !== null || (mode === 'HARDWARE_DEMO' && !hwReachable)}
            className="px-4 py-2.5 bg-slate-900 hover:bg-slate-800 dark:bg-[#4F39F6] dark:hover:bg-[#4330D8] disabled:opacity-40 text-white text-xs font-semibold rounded-xl inline-flex items-center gap-2 shadow-sm"
          >
            <Play className="w-3.5 h-3.5" /> 1. Normal (30–40 RPM)
          </button>

          <button
            onClick={() => handleQuickAction('MECHANICAL_FAULT')}
            disabled={busyAction !== null || (mode === 'HARDWARE_DEMO' && !hwReachable)}
            className="px-4 py-2.5 bg-amber-600 hover:bg-amber-500 disabled:opacity-40 text-white text-xs font-semibold rounded-xl inline-flex items-center gap-2 shadow-sm"
          >
            <ShieldAlert className="w-3.5 h-3.5" /> 2. Mechanical Fault (Ramp &gt; 50 RPM)
          </button>

          <button
            onClick={() => handleQuickAction('MARK_FIXED')}
            disabled={busyAction !== null || (!hasActiveFaultOrIncident && !simStatus?.params?.fault_latched)}
            className="px-4 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-semibold rounded-xl inline-flex items-center gap-2 shadow-sm"
          >
            <CheckCircle2 className="w-3.5 h-3.5" /> Mark Fixed (Back to Normal)
          </button>
        </div>

        {liveState?.active_incident && (
          <div className="text-xs px-3 py-2 rounded-lg bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-700/50 text-rose-900 dark:text-rose-200 flex flex-wrap items-center justify-between gap-2">
            <span>
              <strong>Active Incident:</strong> {liveState.active_incident.incident_id} — {liveState.active_incident.category}: {liveState.active_incident.probable_subtype} (Added to Problem History &amp; PDF Report generated)
            </span>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="scada-card p-5 space-y-4">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Step 1: Choose What You Want to Test</h2>

          <div className="grid grid-cols-2 gap-2.5">
            {Object.entries(catalog).map(([key, cfg]: [string, any]) => (
              <button
                key={key}
                disabled={mode === 'HARDWARE_DEMO' && hwDemoActiveOrLatched}
                onClick={() => setScenario(key)}
                className={`px-3.5 py-2.5 text-xs font-medium rounded-lg border text-left transition-colors disabled:opacity-50 ${
                  scenario === key
                    ? 'bg-slate-900 dark:bg-[#4F39F6] border-slate-900 dark:border-[#4F39F6] text-white'
                    : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-zinc-800'
                }`}
              >
                {cfg.label}
              </button>
            ))}
          </div>

          <div>
            <label className="scada-label block mb-1.5">Specific Problem to Simulate</label>
            <select
              value={subtype}
              disabled={mode === 'HARDWARE_DEMO' && hwDemoActiveOrLatched}
              onChange={(e) => {
                setSubtype(e.target.value);
                if (mode === 'SIMULATION' && simStatus?.active) handleUpdate(scenario, e.target.value);
              }}
              className="scada-input w-full disabled:opacity-50"
            >
              {(catalog[scenario]?.subtypes || []).map((st: any) => (
                <option key={st.id} value={st.id}>
                  {st.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap gap-2 pt-1">
            <button
              onClick={handleStart}
              disabled={mode === 'HARDWARE_DEMO' && (hwDemoActiveOrLatched || !hwConnected || opMode !== 'WEBSITE_CONTROLLED' || !hwArmed)}
              className="px-3.5 py-2 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white text-xs font-medium rounded-lg inline-flex items-center gap-1.5 shadow-sm"
            >
              <Play className="w-3.5 h-3.5" />{' '}
              {mode === 'HARDWARE_DEMO'
                ? 'Start Hardware Demo'
                : simStatus?.active
                ? 'Restart Test'
                : 'Start Test'}
            </button>
            {mode === 'SIMULATION' && simStatus?.active && (
              <button onClick={() => handleUpdate()} className="scada-btn-accent">
                Trigger Problem Now
              </button>
            )}
            {mode === 'SIMULATION' && (
              <button onClick={handleStep} className="scada-btn-secondary">
                <StepForward className="w-3.5 h-3.5" /> Step 1 Second
              </button>
            )}
            <button
              onClick={handleStop}
              className="px-3.5 py-2 bg-red-600 hover:bg-red-500 text-white text-xs font-medium rounded-lg inline-flex items-center gap-1.5 shadow-sm"
            >
              <Square className="w-3.5 h-3.5" /> {mode === 'HARDWARE_DEMO' ? 'Stop Simulation' : 'Stop Test'}
            </button>
          </div>
        </div>

        <div className="scada-card p-5 space-y-4">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Step 2: Adjust Simulated Belt Conditions</h2>

          {[
            { label: 'Target Belt Speed', val: `${cmdRpm} RPM`, min: 30, max: 175, step: 5, raw: cmdRpm, set: setCmdRpm },
            { label: 'Weight / Load on Belt', val: `${loadFactor.toFixed(2)}x`, min: 0.6, max: 2.5, step: 0.1, raw: loadFactor, set: setLoadFactor },
            { label: 'Extra Shaking / Vibration', val: `${vibMult.toFixed(2)}x`, min: 0.5, max: 3.0, step: 0.1, raw: vibMult, set: setVibMult },
            { label: 'Room Temperature', val: `${ambientTemp} °C`, min: 20, max: 55, step: 1, raw: ambientTemp, set: setAmbientTemp },
          ].map((ctl) => (
            <div key={ctl.label} className="space-y-1">
              <div className="flex justify-between text-xs text-slate-600 dark:text-slate-300">
                <span>{ctl.label}</span>
                <span className="font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">{ctl.val}</span>
              </div>
              <input
                type="range"
                min={ctl.min}
                max={ctl.max}
                step={ctl.step}
                value={ctl.raw}
                onChange={(e) => ctl.set(Number(e.target.value))}
                className="w-full accent-[#4F39F6]"
              />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { Play, RefreshCw, RotateCcw, ShieldAlert, ShieldCheck, Square, Unplug, Usb } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api } from '../services/api';
import { LiveState } from '../types/conveyor';

interface ConveyorControlPageProps {
  liveState: LiveState | null;
  simActive: boolean;
  onRefresh: () => void;
}

export const ConveyorControlPage: React.FC<ConveyorControlPageProps> = ({
  liveState,
  simActive,
  onRefresh,
}) => {
  const [ports, setPorts] = useState<any[]>([]);
  const [selectedPort, setSelectedPort] = useState('AUTO');
  const [targetRpm, setTargetRpm] = useState(100);
  const [ackBanner, setAckBanner] = useState<{ status: string; detail: string; cmd_id?: string } | null>(null);
  const [cmdLogs, setCmdLogs] = useState<any[]>([]);

  const loadPortsAndLogs = async () => {
    try {
      const [pRes, lRes] = await Promise.all([api.listPorts(), api.listCommandLogs()]);
      setPorts(pRes.ports || []);
      setCmdLogs(lRes.items || []);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadPortsAndLogs();
  }, []);

  const hwConnected = liveState?.hardware_connection?.connected || false;
  const faultLatched = liveState?.telemetry?.fault_latched || false;
  const opMode = (liveState?.operating_mode || liveState?.telemetry?.operating_mode || 'STANDALONE').toUpperCase();
  const standaloneEnabled = Boolean(liveState?.standalone_enabled ?? liveState?.telemetry?.standalone_enabled);
  const hwArmed = Boolean(liveState?.hardware_armed ?? liveState?.telemetry?.armed);
  const sysState = liveState?.system_state || liveState?.telemetry?.system_state || (hwConnected ? 'STOPPED' : 'DISCONNECTED');
  const stopConf = liveState?.stop_confirmation;
  const mode = simActive ? 'SIMULATION' : 'HARDWARE';
  const canStart = simActive ? !faultLatched : (hwConnected && !faultLatched && (opMode === 'STANDALONE' || hwArmed));
  const diagActive = Boolean(liveState?.motor_startup_diagnostics?.diag_active);

  const handleModeSwitch = async (nextMode: 'STANDALONE' | 'WEBSITE_CONTROLLED') => {
    try {
      const res = await api.setOperatingMode(nextMode);
      setAckBanner({
        status: res.status || (res.accepted ? 'OK' : 'REJECTED'),
        detail: res.detail || `Operating mode set to ${nextMode}`,
        cmd_id: res.cmd_id,
      });
      loadPortsAndLogs();
      onRefresh();
    } catch (e: any) {
      setAckBanner({ status: 'ERROR', detail: e.message });
    }
  };

  const handleArmToggle = async () => {
    try {
      const res = await api.armHardware(!hwArmed);
      setAckBanner({
        status: res.status || (res.accepted ? 'OK' : 'REJECTED'),
        detail: res.detail || (!hwArmed ? 'Hardware armed.' : 'Hardware disarmed.'),
        cmd_id: res.cmd_id,
      });
      loadPortsAndLogs();
      onRefresh();
    } catch (e: any) {
      setAckBanner({ status: 'ERROR', detail: e.message });
    }
  };

  const execCommand = async (cmd: string, rpm?: number) => {
    try {
      const res = await api.sendCommand({ cmd, target_rpm: rpm, mode });
      setAckBanner({
        status: res.status || (res.accepted ? 'OK' : 'REJECTED'),
        detail: res.detail || 'Command processed',
        cmd_id: res.cmd_id,
      });
      loadPortsAndLogs();
      onRefresh();
    } catch (e: any) {
      setAckBanner({ status: 'ERROR', detail: e.message });
    }
  };

  const handleConnect = async () => {
    const res = await api.connectSerial(selectedPort);
    setAckBanner({
      status: res.connected ? 'CONNECTED' : 'FAILED',
      detail: res.connected ? `Connected to ${res.port} at ${res.baud_rate} baud` : res.error || 'Connection failed',
    });
    loadPortsAndLogs();
    onRefresh();
  };

  const handleDisconnect = async () => {
    await api.disconnectSerial();
    setAckBanner({ status: 'DISCONNECTED', detail: 'ESP32 serial connection closed.' });
    onRefresh();
  };

  const handleOutputDiag = async (diagMode: 'DIGITAL_FULL' | 'PWM') => {
    try {
      const res = await api.runOutputDiagnostic(diagMode, 2500);
      setAckBanner({
        status: res.status || (res.accepted ? 'OK' : 'REJECTED'),
        detail: res.detail || `Started bounded 2.5s ${diagMode} diagnostic`,
        cmd_id: res.cmd_id,
      });
      loadPortsAndLogs();
      onRefresh();
    } catch (e: any) {
      setAckBanner({ status: 'ERROR', detail: e.message });
    }
  };

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Motor Control & Hardware Connection"
        useText="Lets you plug in and connect your physical ESP32 board over USB, pick a belt speed, and safely Start, Stop, or Reset the conveyor motor."
        workingText="Finds your Mac USB serial port automatically. For safety, Start Motor is locked when the ESP32 is disconnected or when a fault is latched—you must click Reset Fault first, then Start Motor."
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="scada-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Step 1: Connect ESP32 USB Cable
              </h2>
              <p className="text-xs text-slate-500 dark:text-zinc-400">
                Plug ESP32 into MacBook USB, click Scan Ports, then click Connect.
              </p>
            </div>
            <button onClick={loadPortsAndLogs} className="scada-btn-secondary">
              <RefreshCw className="w-3.5 h-3.5" /> Scan Ports
            </button>
          </div>

          <div className="flex flex-wrap gap-2">
            <select
              value={selectedPort}
              onChange={(e) => setSelectedPort(e.target.value)}
              className="scada-input flex-1 min-w-[220px]"
            >
              <option value="AUTO">Auto-Find ESP32 Port (/dev/cu.*)</option>
              {ports.map((p) => (
                <option key={p.port} value={p.port}>
                  {p.port} — {p.description}
                </option>
              ))}
            </select>

            {!hwConnected ? (
              <button onClick={handleConnect} className="scada-btn-primary">
                <Usb className="w-3.5 h-3.5" /> Connect
              </button>
            ) : (
              <button onClick={handleDisconnect} className="scada-btn-secondary">
                <Unplug className="w-3.5 h-3.5" /> Disconnect
              </button>
            )}
          </div>

          <div className="p-3 bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 rounded-lg text-xs space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-slate-500 dark:text-zinc-400 font-medium">Hardware Link &amp; State</span>
              <div className="flex items-center gap-1.5">
                <span className={hwConnected ? 'pill-green' : 'pill-slate'}>
                  {hwConnected
                    ? `Connected: ${liveState?.hardware_connection?.port}`
                    : 'Not Connected'}
                </span>
                <span className={faultLatched ? 'pill-red' : 'pill-indigo'}>{sysState}</span>
              </div>
            </div>
            <div className="flex items-center justify-between pt-1 border-t border-slate-200/60 dark:border-zinc-800">
              <span className="text-slate-500 dark:text-zinc-400">
                Stop State:{' '}
                <strong className="font-mono text-slate-700 dark:text-zinc-200">
                  {stopConf?.stop_command_issued ? 'Cmd Sent' : 'No Cmd'} ·{' '}
                  {stopConf?.verified_physical_stop
                    ? 'Verified Stop (0 RPM, Hall OK)'
                    : stopConf?.motor_output_disabled && stopConf?.zero_measured_rpm
                    ? 'Output OFF · 0 Measured (Hall Unverified)'
                    : 'Running'}
                </strong>
              </span>
              {!simActive && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    disabled={!hwConnected}
                    onClick={() => handleModeSwitch(opMode === 'STANDALONE' ? 'WEBSITE_CONTROLLED' : 'STANDALONE')}
                    className="px-2.5 py-1 rounded-md border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-950 font-semibold inline-flex items-center gap-1 disabled:opacity-40"
                    title="Switch ESP32 between STANDALONE (default) and WEBSITE_CONTROLLED"
                  >
                    Mode: {opMode === 'STANDALONE' ? 'STANDALONE' : 'WEBSITE'}
                  </button>
                  <button
                    disabled={!hwConnected || opMode !== 'WEBSITE_CONTROLLED'}
                    onClick={handleArmToggle}
                    className="px-2.5 py-1 rounded-md border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-950 font-semibold inline-flex items-center gap-1 disabled:opacity-40"
                  >
                    {hwArmed ? <ShieldAlert className="w-3 h-3 text-amber-600" /> : <ShieldCheck className="w-3 h-3 text-emerald-600" />}
                    {hwArmed ? 'Disarm' : 'Arm HW'}
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="scada-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Step 2: Run &amp; Control the Motor
              </h2>
              <p className="text-xs text-slate-500 dark:text-zinc-400">
                Motor never starts automatically—you stay in full control.
              </p>
            </div>
            <span className={simActive ? 'pill-amber' : 'pill-indigo'}>{mode} MODE</span>
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs font-medium text-slate-600 dark:text-zinc-300">
              <span>Desired Speed: <strong className="font-mono text-slate-900 dark:text-white">{targetRpm} RPM</strong></span>
              <span className="font-mono text-slate-500 dark:text-zinc-400">Power: {Math.round((targetRpm / 180) * 100)}%</span>
            </div>
            <input
              type="range"
              min={20}
              max={180}
              step={5}
              value={targetRpm}
              onChange={(e) => setTargetRpm(Number(e.target.value))}
              className="w-full accent-[#4F39F6]"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              disabled={!canStart}
              onClick={() => execCommand('START_MOTOR', targetRpm)}
              className="px-3.5 py-2 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white text-xs font-medium rounded-full inline-flex items-center gap-1.5 shadow-sm"
            >
              <Play className="w-3.5 h-3.5" /> Start Motor
            </button>
            <button
              disabled={!simActive && !hwConnected}
              onClick={() => execCommand('SET_SPEED', targetRpm)}
              className="scada-btn-primary"
            >
              Update Speed
            </button>
            <button
              disabled={!simActive && !hwConnected}
              onClick={() => execCommand('STOP_MOTOR')}
              className="px-3.5 py-2 bg-red-600 hover:bg-red-500 disabled:opacity-40 text-white text-xs font-medium rounded-full inline-flex items-center gap-1.5 shadow-sm"
            >
              <Square className="w-3.5 h-3.5" /> Stop Motor
            </button>
            <button
              onClick={() => execCommand('RESET_FAULT')}
              className="px-3.5 py-2 bg-amber-500 hover:bg-amber-400 text-white text-xs font-medium rounded-full inline-flex items-center gap-1.5 shadow-sm"
            >
              <RotateCcw className="w-3.5 h-3.5" /> Reset Fault
            </button>
          </div>

          {faultLatched && (
            <div className="text-xs text-red-700 dark:text-rose-300 bg-red-50 dark:bg-rose-500/15 border border-red-200 dark:border-rose-500/30 px-3 py-2 rounded-lg">
              Motor is locked due to a fault. Click <strong>Reset Fault</strong> first, then click <strong>Start Motor</strong>.
            </div>
          )}
          {!simActive && hwConnected && opMode === 'STANDALONE' && !faultLatched && (
            <div className="text-xs text-indigo-800 dark:text-indigo-200 bg-indigo-50 dark:bg-indigo-500/15 border border-indigo-200 dark:border-indigo-500/30 px-3 py-2 rounded-lg">
              ESP32 is in <strong>STANDALONE Mode</strong> (Status: {standaloneEnabled ? 'RUNNING' : 'STOPPED'}). You can run <strong>Start Motor</strong> or bounded hardware diagnostics directly, or switch to <strong>WEBSITE_CONTROLLED</strong> in Step 1 for heartbeat &amp; 4-scenario demo testing.
            </div>
          )}
          {!simActive && hwConnected && opMode === 'WEBSITE_CONTROLLED' && !hwArmed && !faultLatched && (
            <div className="text-xs text-amber-800 dark:text-amber-200 bg-amber-50 dark:bg-amber-500/15 border border-amber-200 dark:border-amber-500/30 px-3 py-2 rounded-lg">
              Hardware is <strong>Disarmed</strong>. Click <strong>Arm HW</strong> in Step 1 first before clicking <strong>Start Motor</strong>.
            </div>
          )}
        </div>
      </div>

      {/* Motor Startup & BTS7960 Diagnostics */}
      <div className="scada-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
              Motor Startup Diagnostics &amp; BTS7960 Output Monitor
            </h3>
            <p className="text-[11px] text-slate-500 dark:text-zinc-400">
              Live hardware pin states, calibrated vs applied LEDC PWM duty, Hall pulses, and exact ESP32 ACK/NACK or shutdown reasons.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {!simActive && (
              <>
                <button
                  disabled={!hwConnected || faultLatched || diagActive || (opMode === 'WEBSITE_CONTROLLED' && !hwArmed)}
                  onClick={() => handleOutputDiag('DIGITAL_FULL')}
                  className="px-2.5 py-1 rounded-md border border-indigo-300 dark:border-indigo-700 bg-indigo-50 dark:bg-indigo-950/50 text-indigo-800 dark:text-indigo-200 text-xs font-semibold disabled:opacity-40"
                  title="Run a bounded 2.5s pure digital HIGH test on RPWM GPIO25 with all fault protections active"
                >
                  Test Digital HIGH (2.5s)
                </button>
                <button
                  disabled={!hwConnected || faultLatched || diagActive || (opMode === 'WEBSITE_CONTROLLED' && !hwArmed)}
                  onClick={() => handleOutputDiag('PWM')}
                  className="px-2.5 py-1 rounded-md border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-950 text-slate-800 dark:text-zinc-200 text-xs font-semibold disabled:opacity-40"
                  title="Run a bounded 2.5s 1 kHz LEDC PWM kickstart + steady test on RPWM GPIO25"
                >
                  Test PWM 1 kHz (2.5s)
                </button>
              </>
            )}
            <span className={liveState?.motor_startup_diagnostics?.pwm_initialized !== false ? 'pill-green' : 'pill-red'}>
              {liveState?.motor_startup_diagnostics?.pwm_initialized !== false ? 'LEDC PWM READY' : 'PWM INIT FAILED'}
            </span>
          </div>
        </div>

        {(() => {
          const d = liveState?.motor_startup_diagnostics;
          const ackDetail =
            ackBanner?.detail ||
            liveState?.command_acknowledgement?.detail ||
            d?.last_ack_detail ||
            '—';
          const outDiag = d?.last_output_diagnostic;
          return (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
              {[
                ['ESP32 Mode', d?.operating_mode || opMode],
                ['Drive Output', d ? `${d.drive_output_mode || 'STOPPED'} (${d.ledc_actual_freq_hz ?? 0} Hz)` : 'STOPPED'],
                ['Target / Actual RPM', d ? `${d.target_rpm.toFixed(1)} / ${d.actual_rpm.toFixed(1)}` : '0.0 / 0.0'],
                ['Calc / Applied PWM', d ? `${d.calculated_pwm_duty}% / ${d.applied_pwm_duty}%` : '0% / 0%'],
                ['BTS7960 EN / LPWM', d ? `${d.r_en_state ? 'H' : 'L'}/${d.l_en_state ? 'H' : 'L'} · L:${d.lpwm_state ? 'H' : 'L'}` : 'L/L · L:L'],
                ['Hall GPIO32 / Delta', d ? `${d.hall_pin_state ? 'MAG' : 'OPEN'} · Δ${d.last_run_hall_delta ?? 0}` : 'OPEN · Δ0'],
              ].map(([label, val]) => (
                <div key={label} className="p-2.5 rounded-lg bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                  <div className="text-[10px] uppercase tracking-wider text-slate-400">{label}</div>
                  <div className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5 truncate">{val}</div>
                </div>
              ))}
              <div className="col-span-2 sm:col-span-3 p-2.5 rounded-lg bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Last Exact ACK / NACK Detail</div>
                <div className="font-mono font-semibold text-indigo-700 dark:text-indigo-300 mt-0.5 break-all">{ackDetail}</div>
              </div>
              <div className="col-span-2 sm:col-span-3 p-2.5 rounded-lg bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Exact Motor Shutdown / Latch Reason</div>
                <div className="font-mono font-semibold text-rose-700 dark:text-rose-300 mt-0.5 break-all">
                  {d?.motor_shutdown_reason || liveState?.telemetry?.fault_reason || 'NONE'}
                </div>
              </div>
              {(d?.last_diag_conclusion && d.last_diag_conclusion !== 'NONE') || outDiag ? (
                <div className="col-span-2 sm:col-span-3 lg:col-span-6 p-2.5 rounded-lg bg-indigo-50/60 dark:bg-indigo-950/30 border border-indigo-200/80 dark:border-indigo-800/60 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-indigo-600 dark:text-indigo-300 font-semibold">
                      Latest Digital vs PWM Hardware Diagnostic Result
                    </div>
                    <div className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5">
                      {outDiag?.conclusion || d?.last_diag_conclusion} · Mode: {outDiag?.mode || '—'} · Hall Δ: {outDiag?.hall_delta ?? d?.last_run_hall_delta ?? 0} · Max RPM: {outDiag?.max_rpm ?? d?.last_run_max_rpm ?? 0} · Peak Vib: {outDiag?.peak_vib_rms ?? d?.last_run_peak_vib ?? 0}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          );
        })()}
      </div>

      {ackBanner && (
        <div className="scada-card p-3.5 flex items-center justify-between text-xs">
          <div className="flex items-center gap-2.5">
            <span className="pill-indigo">{ackBanner.status}</span>
            <span className="text-slate-700 dark:text-zinc-200">{ackBanner.detail}</span>
          </div>
          {ackBanner.cmd_id && <span className="font-mono text-slate-400">{ackBanner.cmd_id}</span>}
        </div>
      )}

      <div className="scada-card p-5">
        <div className="mb-3">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Recent Commands Sent</h3>
          <p className="text-[11px] text-slate-500 dark:text-zinc-400">
            Shows every Start, Stop, Speed, or Reset command and whether the security check and ESP32 accepted it.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-500 dark:text-zinc-400 bg-slate-50 dark:bg-zinc-900 border-y border-slate-200 dark:border-zinc-800 text-left">
                <th className="py-2.5 px-3 font-medium">Time</th>
                <th className="py-2.5 px-3 font-medium">Command</th>
                <th className="py-2.5 px-3 font-medium">Mode</th>
                <th className="py-2.5 px-3 font-medium">Security Check</th>
                <th className="py-2.5 px-3 font-medium">Result</th>
                <th className="py-2.5 px-3 font-medium">Message</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
              {cmdLogs.slice(0, 12).map((c) => (
                <tr key={c.cmd_id} className="text-slate-700 dark:text-zinc-300 hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                  <td className="py-2.5 px-3 font-mono text-slate-500 dark:text-zinc-400">{new Date(c.timestamp).toLocaleTimeString()}</td>
                  <td className="py-2.5 px-3 font-mono font-medium text-slate-900 dark:text-white">{c.command}</td>
                  <td className="py-2.5 px-3">{c.source_mode}</td>
                  <td className="py-2.5 px-3">{c.auth_verified ? 'Passed' : 'Blocked'}</td>
                  <td className="py-2.5 px-3">
                    <span className={c.ack_status === 'OK' ? 'pill-green' : c.ack_status === 'REJECTED' ? 'pill-red' : 'pill-amber'}>
                      {c.ack_status}
                    </span>
                  </td>
                  <td className="py-2.5 px-3 text-slate-500 dark:text-zinc-400 truncate max-w-md">{c.ack_detail}</td>
                </tr>
              ))}
              {cmdLogs.length === 0 && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-slate-400">
                    No commands sent yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

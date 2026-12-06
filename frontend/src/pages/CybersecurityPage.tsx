import React, { useEffect, useState } from 'react';
import { ShieldAlert, ShieldCheck } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api } from '../services/api';
import { LiveState } from '../types/conveyor';

export const CybersecurityPage: React.FC<{ liveState: LiveState | null }> = ({ liveState }) => {
  const [events, setEvents] = useState<any[]>([]);
  const [filterCls, setFilterCls] = useState('');
  const [testResult, setTestResult] = useState<{ status: string; detail: string } | null>(null);

  const loadEvents = async () => {
    try {
      const res = await api.listSecurityEvents(filterCls || undefined);
      setEvents(res.items || []);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadEvents();
    const id = window.setInterval(loadEvents, 5000);
    return () => clearInterval(id);
  }, [filterCls]);

  const runSecurityProbe = async (probeType: 'unauth' | 'replay' | 'manipulated') => {
    try {
      let res;
      if (probeType === 'unauth') {
        res = await api.sendCommand({
          cmd: 'START_MOTOR',
          target_rpm: 120,
          mode: 'SIMULATION',
          auth_token: 'INVALID-ROGUE-TOKEN',
          session_id: 'LOCAL-IDS-TEST',
        });
      } else if (probeType === 'replay') {
        res = await api.sendCommand({
          cmd: 'START_MOTOR',
          target_rpm: 100,
          mode: 'SIMULATION',
          seq: 1,
          session_id: 'LOCAL-IDS-TEST',
        });
      } else {
        res = await api.sendCommand({
          cmd: 'START_MOTOR',
          target_rpm: 420,
          mode: 'SIMULATION',
          hmac_signature: '0000tampered_hmac_signature0000',
          session_id: 'LOCAL-IDS-TEST',
        });
      }
      setTestResult({ status: res.status || 'BLOCKED', detail: res.detail || 'Rejected by IDS' });
      loadEvents();
    } catch (e: any) {
      setTestResult({ status: 'ERROR', detail: e.message });
    }
  };

  const sv = liveState?.security_verdict;

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Security Guard (Blocks Fake Commands)"
        useText="Protects the conveyor motor so hackers or wrong programs cannot secretly start, speed up, or fake sensor readings."
        workingText="Every command must pass 4 safety locks (secret token, digital signature, step number, and speed check). If someone tries a fake or repeated command, it is blocked here and saved in the log below."
      />
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="scada-card p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Security Status Now</h2>
            {sv?.detected ? (
              <span className="pill-red">
                <ShieldAlert className="w-3.5 h-3.5" /> {sv.classification}
              </span>
            ) : (
              <span className="pill-green">
                <ShieldCheck className="w-3.5 h-3.5" /> Connection Safe
              </span>
            )}
          </div>
          <div className="text-sm font-semibold text-slate-900 dark:text-white">
            {sv?.detected ? sv.attack_type : 'All Commands & Sensors Verified Safe'}
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            {sv?.description || 'Password check, digital seal (HMAC), old-message blocking, and sensor sanity checks are all working normally.'}
          </p>
          {liveState?.simulated_evidence?.rejected_command && (
            <div className="p-3 rounded-lg bg-rose-50 dark:bg-rose-500/10 border border-rose-200 dark:border-rose-500/30 text-xs text-rose-900 dark:text-rose-200 space-y-1">
              <div className="font-semibold">Latest Rejected Command Validation Test</div>
              <div className="font-mono text-[11px]">
                Command: {liveState.simulated_evidence.rejected_command.cmd || liveState.simulated_evidence.rejected_command.command || 'START_MOTOR'} · Reason:{' '}
                {liveState.simulated_evidence.rejected_command.rejection_reason || 'Unauthorized'}
              </div>
            </div>
          )}
        </div>

        <div className="scada-card p-5 space-y-3">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Try Blocking Fake Commands (Safe Test)</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Click any button below to send a harmless fake attack to the security system and watch it block it—your real motor will not move.
          </p>
          <div className="flex flex-wrap gap-2">
            <button onClick={() => runSecurityProbe('unauth')} className="scada-btn-secondary">
              Test Wrong Password
            </button>
            <button onClick={() => runSecurityProbe('replay')} className="scada-btn-secondary">
              Test Old Repeated Message
            </button>
            <button onClick={() => runSecurityProbe('manipulated')} className="scada-btn-secondary">
              Test Changed Speed Command
            </button>
          </div>
          {testResult && (
            <div className="p-2.5 bg-slate-50 dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 rounded-lg text-xs flex items-center gap-2">
              <span className="pill-red">{testResult.status}</span>
              <span className="text-slate-700 dark:text-slate-300">{testResult.detail}</span>
            </div>
          )}
        </div>
      </div>

      <div className="scada-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Blocked Attacks &amp; Security Log</h3>
          <select value={filterCls} onChange={(e) => setFilterCls(e.target.value)} className="scada-input">
            <option value="">Show All Events</option>
            <option value="VERIFIED_SECURITY_VIOLATION">Confirmed Attack Blocked</option>
            <option value="SUSPECTED_ATTACK">Suspicious Activity</option>
            <option value="COMM_FAILURE">Lost Connection / Cable Issue</option>
          </select>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-zinc-900 border-y border-slate-200 dark:border-zinc-800 text-left">
                <th className="py-2.5 px-3 font-medium">Time</th>
                <th className="py-2.5 px-3 font-medium">What Was Tried</th>
                <th className="py-2.5 px-3 font-medium">Risk Level</th>
                <th className="py-2.5 px-3 font-medium">Result</th>
                <th className="py-2.5 px-3 font-medium">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
              {events.map((e) => (
                <tr key={e.event_uid} className="text-slate-700 dark:text-slate-300 hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                  <td className="py-2.5 px-3 font-mono text-slate-500 dark:text-slate-400">{new Date(e.timestamp).toLocaleTimeString()}</td>
                  <td className="py-2.5 px-3 font-mono font-medium text-red-600 dark:text-rose-400">{e.attack_type}</td>
                  <td className="py-2.5 px-3"><span className="pill-slate">{e.classification}</span></td>
                  <td className="py-2.5 px-3"><span className="pill-green">{e.blocked ? 'BLOCKED' : 'SAVED'}</span></td>
                  <td className="py-2.5 px-3 text-slate-500 dark:text-slate-400 max-w-md">{e.description}</td>
                </tr>
              ))}
              {events.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-8 text-center text-slate-400 dark:text-zinc-500">
                    No attacks or security problems recorded yet. Click a test button above to try!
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

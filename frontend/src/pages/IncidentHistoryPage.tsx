import React, { useEffect, useState } from 'react';
import { CheckCircle, FileDown } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api, authDownloadUrl } from '../services/api';
import { IncidentItem } from '../types/conveyor';

export const IncidentHistoryPage: React.FC<{ onRefresh?: () => void }> = ({ onRefresh }) => {
  const [incidents, setIncidents] = useState<IncidentItem[]>([]);
  const [selected, setSelected] = useState<IncidentItem | null>(null);
  const [category, setCategory] = useState('');
  const [status, setStatus] = useState('');
  const [reportNotice, setReportNotice] = useState<string | null>(null);

  const load = async () => {
    try {
      const res = await api.listIncidents({ category, resolution_status: status, page_size: 50 });
      setIncidents(res.items || []);
      if (!selected && res.items?.length) {
        setSelected(res.items[0]);
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    load();
  }, [category, status]);

  const handleResolve = async (incId: string) => {
    await api.resolveIncident(incId, 'RESOLVED', 'Verified and resolved via dashboard.');
    await load();
    onRefresh?.();
  };

  const handleExport = async (incId: string, fmt: string) => {
    const res = await api.generateReport(incId, fmt);
    setReportNotice(`Generated ${res.format} report: ${res.file_name}`);
    window.open(authDownloadUrl(`/reports/download/${res.report_id}`), '_blank');
  };

  const totalCount = incidents.length;
  const openCount = incidents.filter((i) => i.resolution_status === 'OPEN').length;
  const criticalCount = incidents.filter((i) => i.severity === 'CRITICAL').length;
  const resolvedCount = incidents.filter((i) => i.resolution_status === 'RESOLVED').length;

  const summaryCards = [
    { title: 'All Recorded Problems', val: totalCount, pill: 'Everything', pillCls: 'pill-indigo', bg: 'bg-[#8BA3F8]' },
    { title: 'Unresolved Right Now', val: openCount, pill: 'Needs Check', pillCls: 'pill-red', bg: 'bg-[#F29F74]' },
    { title: 'Serious (Stopped Motor)', val: criticalCount, pill: 'Auto-Stopped', pillCls: 'pill-amber', bg: 'bg-[#FCD36A]' },
    { title: 'Fixed & Cleared', val: resolvedCount, pill: 'Done', pillCls: 'pill-green', bg: 'bg-[#6BE08E]' },
  ];

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Past Problems Log (Incident History)"
        useText="Keeps a clean diary of every breakdown, sensor error, or security alert so engineers can review what happened, fix it, and download a PDF report."
        workingText="If the same fault repeats for several seconds, it gets grouped into one tidy row instead of spamming 100 rows. Click any row on the left to read why it happened and mark it as Resolved."
      />
      <div>
        <h1 className="text-2xl font-bold text-[#18181B] dark:text-white tracking-tight">Problem History</h1>
        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
          Repeated alerts from the same ongoing fault are grouped into one clean entry until marked resolved.
        </p>
      </div>

      {/* Summary Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {summaryCards.map((c) => (
          <div key={c.title} className="rounded-[20px] overflow-hidden shadow-[0_6px_20px_rgba(15,23,42,0.04)] bg-white dark:bg-[#111113] border border-slate-200/60 dark:border-zinc-800">
            <div className={`${c.bg} px-4 pt-2.5 pb-4 text-xs font-semibold text-slate-900`}>
              {c.title}
            </div>
            <div className="-mt-2.5 bg-white dark:bg-[#111113] rounded-t-[18px] px-4 py-3.5 flex items-baseline justify-between">
              <span className="text-2xl font-bold text-[#18181B] dark:text-white tabular-nums">{c.val}</span>
              <span className={c.pillCls}>{c.pill}</span>
            </div>
          </div>
        ))}
      </div>

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          <select value={category} onChange={(e) => setCategory(e.target.value)} className="scada-input">
            <option value="">All Types of Problems</option>
            <option value="Mechanical Fault">Mechanical Fault (Belt/Motor)</option>
            <option value="Sensor Fault">Sensor Wiring Problem</option>
            <option value="Cyberattack">Blocked Security Attack</option>
            <option value="Communication Failure">Lost USB Connection</option>
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value)} className="scada-input">
            <option value="">Any Status</option>
            <option value="OPEN">Needs Fixing (OPEN)</option>
            <option value="ACKNOWLEDGED">Seen (ACKNOWLEDGED)</option>
            <option value="RESOLVED">Fixed (RESOLVED)</option>
          </select>
        </div>

        {reportNotice && (
          <div className="text-xs font-medium text-emerald-700 bg-emerald-50 border border-emerald-200 px-3.5 py-1.5 rounded-full">
            {reportNotice}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="bento-card p-5 lg:col-span-2 overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-400 border-b border-slate-100 dark:border-zinc-800 text-left uppercase text-[10px] tracking-wider">
                <th className="py-2.5 px-3 font-semibold">Case ID</th>
                <th className="py-2.5 px-3 font-semibold">Type</th>
                <th className="py-2.5 px-3 font-semibold">What Happened</th>
                <th className="py-2.5 px-3 font-semibold">Time</th>
                <th className="py-2.5 px-3 font-semibold">Urgency</th>
                <th className="py-2.5 px-3 font-semibold">Repeats</th>
                <th className="py-2.5 px-3 font-semibold">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
              {incidents.map((inc) => (
                <tr
                  key={inc.incident_id}
                  onClick={() => setSelected(inc)}
                  className={`cursor-pointer hover:bg-slate-50/80 dark:hover:bg-zinc-900/50 transition-colors ${
                    selected?.incident_id === inc.incident_id ? 'bg-indigo-50/60 dark:bg-[#4F39F6]/15' : ''
                  }`}
                >
                  <td className="py-3 px-3 font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">
                    <div>{inc.incident_id}</div>
                    {inc.offline_recorded && (
                      <span className="inline-block mt-0.5 text-[10px] px-1.5 py-0.5 rounded bg-indigo-100 dark:bg-indigo-500/20 text-indigo-700 dark:text-indigo-300">
                        OFFLINE SYNCED
                      </span>
                    )}
                  </td>
                  <td className="py-3 px-3 text-slate-600 dark:text-slate-300">{inc.category}</td>
                  <td className="py-3 px-3 text-slate-900 dark:text-white font-semibold">{inc.probable_subtype}</td>
                  <td className="py-3 px-3 text-slate-500 dark:text-zinc-400 whitespace-nowrap font-mono text-[11px]">
                    {new Date(inc.timestamp).toLocaleString()}
                  </td>
                  <td className="py-3 px-3">
                    <span className={inc.severity === 'CRITICAL' ? 'pill-red' : 'pill-amber'}>
                      {inc.severity}
                    </span>
                  </td>
                  <td className="py-3 px-3 font-mono text-slate-600 dark:text-zinc-300">{inc.event_count}</td>
                  <td className="py-3 px-3">
                    <span className={inc.resolution_status === 'RESOLVED' ? 'pill-green' : 'pill-red'}>
                      {inc.resolution_status}
                    </span>
                  </td>
                </tr>
              ))}
              {incidents.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-slate-400 dark:text-zinc-500">
                    No problems logged yet—everything is clean!
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="bento-card p-5 space-y-4">
          {selected ? (
            <>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-mono text-[11px] font-semibold text-[#4F39F6] dark:text-indigo-400">{selected.incident_id}</div>
                  <div className="text-base font-bold text-[#18181B] dark:text-white mt-0.5">{selected.probable_subtype}</div>
                </div>
                {selected.resolution_status !== 'RESOLVED' && (
                  <button
                    onClick={() => handleResolve(selected.incident_id)}
                    className="px-3 py-1.5 text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white rounded-full inline-flex items-center gap-1"
                  >
                    <CheckCircle className="w-3.5 h-3.5" /> Mark Fixed
                  </button>
                )}
              </div>

              <div className="text-xs space-y-1.5 text-slate-600 dark:text-slate-300 bg-[#F8F9FD] dark:bg-zinc-900 p-3.5 border border-slate-200/70 dark:border-zinc-800 rounded-2xl">
                <div><span className="text-slate-400">Recorded At:</span> <span className="font-mono text-slate-800 dark:text-slate-100">{new Date(selected.timestamp).toLocaleString()}</span></div>
                {selected.offline_recorded && (
                  <>
                    <div><span className="text-slate-400">Offline ID:</span> <span className="font-mono font-semibold text-indigo-700 dark:text-indigo-300">{selected.offline_incident_id}</span></div>
                    <div><span className="text-slate-400">ESP32 Uptime / Epoch:</span> <span className="font-mono text-slate-800 dark:text-slate-100">{selected.recorded_uptime_ms ?? '—'} ms · epoch {selected.recorded_boot_epoch ?? '—'}</span></div>
                    <div><span className="text-slate-400">Synced At:</span> <span className="font-mono text-slate-800 dark:text-slate-100">{selected.synced_at ? new Date(selected.synced_at).toLocaleString() : '—'} ({selected.timestamp_source || 'SYNC'})</span></div>
                  </>
                )}
                <div><span className="text-slate-400">Part Involved:</span> <span className="font-semibold text-slate-800 dark:text-slate-100">{selected.affected_component}</span></div>
                {selected.scenario_run_id && (
                  <div><span className="text-slate-400">Scenario Run ID:</span> <span className="font-mono font-semibold text-slate-800 dark:text-slate-100">{selected.scenario_run_id}</span></div>
                )}
                <div><span className="text-slate-400">Auto-Safety Action:</span> <span className="font-semibold text-slate-800 dark:text-slate-100">{selected.protective_action}</span></div>
                <div><span className="text-slate-400">Reaction Speed:</span> <span className="font-mono text-slate-800 dark:text-slate-100">{selected.detection_latency_ms} ms</span></div>
                <div><span className="text-slate-400">Motor Stopped Safely:</span> <span className="font-semibold text-slate-800 dark:text-slate-100">{selected.motor_stop_confirmed ? 'Yes (0 RPM)' : 'No / Pending'}</span></div>
              </div>

              {selected.simulated_evidence && (
                <div className="text-xs bg-amber-50/70 dark:bg-amber-500/10 border border-amber-200/80 dark:border-amber-500/30 p-3 rounded-2xl text-amber-950 dark:text-amber-200">
                  <div className="font-semibold mb-1">Separately Labelled Hardware Demo Evidence</div>
                  <div className="font-mono text-[11px] break-all">
                    {selected.simulated_evidence.note || JSON.stringify(selected.simulated_evidence)}
                  </div>
                </div>
              )}

              <div className="text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
                <span className="font-semibold text-slate-900 dark:text-white">Why AI Flagged This: </span>
                {selected.shap_explanation?.human_explanation || 'N/A'}
              </div>

              <div className="text-xs text-[#3b29cc] dark:text-indigo-200 bg-indigo-50/70 dark:bg-[#4F39F6]/15 p-3.5 rounded-2xl border border-indigo-200/60 dark:border-indigo-500/30 leading-relaxed">
                <span className="font-semibold">How to Fix It: </span>
                {selected.recommended_action}
              </div>

              <div className="pt-2 border-t border-slate-100 dark:border-zinc-800">
                <div className="scada-label mb-2">Save Report File</div>
                <div className="flex flex-wrap gap-2">
                  {['PDF', 'HTML', 'JSON', 'CSV'].map((fmt) => (
                    <button key={fmt} onClick={() => handleExport(selected.incident_id, fmt)} className="scada-btn-secondary">
                      <FileDown className="w-3.5 h-3.5" /> {fmt}
                    </button>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <div className="text-xs text-slate-400 dark:text-zinc-500 py-10 text-center">
              Click any row in the list on the left to read its full details and download a report.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

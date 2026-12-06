import React, { useEffect, useState } from 'react';
import { Download, FilePlus } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api, authDownloadUrl } from '../services/api';

export const ReportsPage: React.FC = () => {
  const [reports, setReports] = useState<any[]>([]);
  const [incidents, setIncidents] = useState<any[]>([]);
  const [selectedInc, setSelectedInc] = useState('');
  const [fmt, setFmt] = useState('PDF');

  const load = async () => {
    try {
      const [rRes, iRes] = await Promise.all([
        api.listReports(),
        api.listIncidents({ page_size: 25 }),
      ]);
      setReports(rRes.items || []);
      setIncidents(iRes.items || []);
      if (!selectedInc && iRes.items?.length) {
        setSelectedInc(iRes.items[0].incident_id);
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleGenerate = async () => {
    if (!selectedInc) return;
    await api.generateReport(selectedInc, fmt);
    load();
  };

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Printable Summary Reports"
        useText="Creates ready-to-share PDF, webpage (HTML), spreadsheet (CSV), or data (JSON) reports for any problem that happened."
        workingText="Pick a recorded problem from the dropdown and click Create Report. The server automatically draws the graphs and sensor numbers into a clean document you can save or print."
      />
      <div className="scada-card p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Create a New Report</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Includes what happened, sensor graphs, AI reasoning charts, and how to fix it.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={selectedInc} onChange={(e) => setSelectedInc(e.target.value)} className="scada-input">
            {incidents.length === 0 && <option value="">No recorded problems yet</option>}
            {incidents.map((i) => (
              <option key={i.incident_id} value={i.incident_id}>
                {i.incident_id} — {i.probable_subtype}
              </option>
            ))}
          </select>
          <select value={fmt} onChange={(e) => setFmt(e.target.value)} className="scada-input">
            <option value="PDF">PDF Document</option>
            <option value="HTML">Web Page (HTML)</option>
            <option value="JSON">Data (JSON)</option>
            <option value="CSV">Spreadsheet (CSV)</option>
          </select>
          <button disabled={!selectedInc} onClick={handleGenerate} className="scada-btn-primary">
            <FilePlus className="w-3.5 h-3.5" /> Create Report
          </button>
        </div>
      </div>

      <div className="scada-card p-5">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-white mb-3">Saved Reports Ready to Download</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-zinc-900 border-y border-slate-200 dark:border-zinc-800 text-left">
                <th className="py-2.5 px-3 font-medium">Report #</th>
                <th className="py-2.5 px-3 font-medium">Problem Case #</th>
                <th className="py-2.5 px-3 font-medium">File Type</th>
                <th className="py-2.5 px-3 font-medium">File Size</th>
                <th className="py-2.5 px-3 font-medium">Created On</th>
                <th className="py-2.5 px-3 font-medium">Download</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
              {reports.map((r) => (
                <tr key={r.report_id} className="text-slate-700 dark:text-slate-300 hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                  <td className="py-2.5 px-3 font-mono font-medium text-indigo-600 dark:text-indigo-400">{r.report_id}</td>
                  <td className="py-2.5 px-3 font-mono">{r.incident_id}</td>
                  <td className="py-2.5 px-3"><span className="pill-slate">{r.format}</span></td>
                  <td className="py-2.5 px-3 font-mono">{(r.file_size_bytes / 1024).toFixed(1)} KB</td>
                  <td className="py-2.5 px-3 text-slate-500">{new Date(r.created_at).toLocaleString()}</td>
                  <td className="py-2.5 px-3">
                    <a
                      href={authDownloadUrl(`/reports/download/${r.report_id}`)}
                      target="_blank"
                      rel="noreferrer"
                      className="scada-btn-secondary py-1 px-2.5"
                    >
                      <Download className="w-3 h-3" /> Download
                    </a>
                  </td>
                </tr>
              ))}
              {reports.length === 0 && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-slate-400 dark:text-zinc-500">
                    No reports created yet. Once a problem occurs (or is simulated), you can generate a report here.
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

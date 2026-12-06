import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Clock, Download, RefreshCw } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { usePreferences } from '../hooks/usePreferences';
import { api, authDownloadUrl } from '../services/api';
import { LiveState } from '../types/conveyor';

interface SensorReadingsLogPageProps {
  liveState: LiveState | null;
}

interface TelemetryRow {
  id: number;
  timestamp: string;
  source_mode: string;
  sequence: number;
  commanded_rpm: number;
  actual_rpm: number;
  temperature: number;
  temperature_1?: number | null;
  temperature_2?: number | null;
  vibration_rms: number;
  acceleration_x: number;
  acceleration_y: number;
  acceleration_z: number;
  pwm_duty: number;
  motor_status: string;
}

export const SensorReadingsLogPage: React.FC<SensorReadingsLogPageProps> = ({ liveState }) => {
  const { prefs } = usePreferences();
  const [rawRows, setRawRows] = useState<TelemetryRow[]>([]);
  const [sourceFilter, setSourceFilter] = useState<'ALL' | 'HARDWARE' | 'SIMULATION'>('ALL');
  const [loading, setLoading] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(30);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string>('');

  const formatTemp = (c: number | null | undefined) => {
    if (c === null || c === undefined || Number.isNaN(c)) return '—';
    return prefs.tempUnit === 'F'
      ? `${((c * 9) / 5 + 32).toFixed(2)} °F`
      : `${Number(c).toFixed(2)} °C`;
  };

  const fetchRows = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getTelemetryHistory(
        180,
        1000,
        sourceFilter === 'ALL' ? undefined : sourceFilter
      );
      setRawRows(res.items || []);
      setLastUpdatedAt(new Date().toLocaleTimeString());
      setSecondsLeft(30);
    } catch {
      // ignore transient network errors
    } finally {
      setLoading(false);
    }
  }, [sourceFilter]);

  useEffect(() => {
    fetchRows();
  }, [fetchRows]);

  // Auto-refresh every 30 seconds with a 1-second countdown indicator
  useEffect(() => {
    const id = window.setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          fetchRows();
          return 30;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(id);
  }, [fetchRows]);

  // Bucket raw telemetry into 30-second intervals (latest sample per 30s window, newest first)
  const intervalRows = useMemo(() => {
    const buckets = new Map<number, TelemetryRow>();
    for (const row of rawRows) {
      const ms = Date.parse(row.timestamp);
      if (Number.isNaN(ms)) continue;
      const bucket = Math.floor(ms / 30000) * 30000;
      const existing = buckets.get(bucket);
      if (!existing || Date.parse(existing.timestamp) <= ms) {
        buckets.set(bucket, row);
      }
    }
    return Array.from(buckets.entries())
      .sort((a, b) => b[0] - a[0])
      .map(([bucketMs, row]) => ({ bucketMs, ...row }));
  }, [rawRows]);

  const latest = intervalRows[0] || null;
  const liveTel = liveState?.telemetry;

  return (
    <div className="space-y-5">
      <SectionGuide
        title="30-Second Sensor Readings Log"
        useText="Displays timestamped sensor snapshots every 30 seconds (RPM, dual DS18B20 temperatures, MPU6500 vibration & 3-axis acceleration, and PWM duty) so you can inspect steady operation or fault progression at a glance."
        workingText="Automatically groups stored telemetry into 30-second intervals and refreshes every 30 seconds while keeping full live status visible at the top."
      />

      {/* Top Controls + Countdown */}
      <div className="scada-card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {(['ALL', 'HARDWARE', 'SIMULATION'] as const).map((src) => (
            <button
              key={src}
              onClick={() => setSourceFilter(src)}
              className={`px-3.5 py-1.5 text-xs font-semibold rounded-xl border transition-colors ${
                sourceFilter === src
                  ? 'bg-[#26272B] dark:bg-[#4F39F6] border-[#26272B] dark:border-[#4F39F6] text-white'
                  : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-600 dark:text-zinc-300'
              }`}
            >
              {src === 'ALL' ? 'All Sources' : src === 'HARDWARE' ? 'Real ESP32 Hardware' : 'Simulator'}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <span className="pill-indigo font-mono inline-flex items-center gap-1.5">
            <Clock className="w-3.5 h-3.5" /> Next 30s update in {secondsLeft}s
          </span>
          {lastUpdatedAt && (
            <span className="text-slate-500 dark:text-zinc-400">
              Updated {lastUpdatedAt}
            </span>
          )}
          <button
            onClick={fetchRows}
            disabled={loading}
            className="scada-btn-secondary"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh Now
          </button>
          <a href={authDownloadUrl('/telemetry/export.csv')} className="scada-btn-secondary">
            <Download className="w-3.5 h-3.5" /> Export CSV
          </a>
        </div>
      </div>

      {/* Latest Snapshot Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">Actual / Target RPM</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {(liveTel?.actual_rpm ?? latest?.actual_rpm ?? 0).toFixed(1)} / {(liveTel?.commanded_rpm ?? latest?.commanded_rpm ?? 0).toFixed(1)}
          </div>
        </div>
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">Temp #1 (DS18B20)</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {formatTemp(liveTel?.temperature_1 ?? liveTel?.temperature ?? latest?.temperature_1 ?? latest?.temperature)}
          </div>
        </div>
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">Temp #2 (DS18B20)</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {formatTemp(liveTel?.temperature_2 ?? latest?.temperature_2)}
          </div>
        </div>
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">Vibration RMS</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {(liveTel?.vibration_rms ?? latest?.vibration_rms ?? 0).toFixed(3)} m/s²
          </div>
        </div>
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">PWM Duty</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {liveTel?.pwm_duty ?? latest?.pwm_duty ?? 0}%
          </div>
        </div>
        <div className="scada-card p-3.5">
          <div className="text-slate-500 dark:text-zinc-400">Motor State</div>
          <div className="text-base font-bold font-mono text-slate-900 dark:text-white mt-1">
            {liveTel?.motor_status ?? latest?.motor_status ?? 'STOPPED'}
          </div>
        </div>
      </div>

      {/* 30-Second Interval Table */}
      <div className="scada-card overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
            30-Second Interval Sensor Readings ({intervalRows.length} entries)
          </h3>
          <span className="text-xs text-slate-500 dark:text-zinc-400">
            Showing newest 30s intervals first
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-slate-500 dark:text-zinc-400 border-b border-slate-100 dark:border-zinc-800 bg-slate-50/70 dark:bg-zinc-900/50">
                <th className="py-2.5 px-4">Time (30s Step)</th>
                <th className="py-2.5 px-3">Source</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Actual RPM</th>
                <th className="py-2.5 px-3">Target RPM</th>
                <th className="py-2.5 px-3">PWM</th>
                <th className="py-2.5 px-3">Temp #1</th>
                <th className="py-2.5 px-3">Temp #2</th>
                <th className="py-2.5 px-3">Vib RMS</th>
                <th className="py-2.5 px-4">Accel X / Y / Z (m/s²)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800/80">
              {intervalRows.length > 0 ? (
                intervalRows.map((row) => (
                  <tr key={`${row.bucketMs}-${row.id}`} className="hover:bg-slate-50/70 dark:hover:bg-zinc-900/40">
                    <td className="py-2.5 px-4 font-mono whitespace-nowrap text-slate-800 dark:text-zinc-200">
                      {new Date(row.timestamp).toLocaleTimeString()}
                    </td>
                    <td className="py-2.5 px-3">
                      <span className={row.source_mode === 'HARDWARE' ? 'pill-indigo' : 'pill-slate'}>
                        {row.source_mode}
                      </span>
                    </td>
                    <td className="py-2.5 px-3">
                      <span
                        className={
                          row.motor_status === 'RUNNING'
                            ? 'pill-green'
                            : row.motor_status === 'FAULT_LATCHED'
                            ? 'pill-red'
                            : 'pill-slate'
                        }
                      >
                        {row.motor_status}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 font-mono font-semibold text-slate-900 dark:text-white">
                      {Number(row.actual_rpm ?? 0).toFixed(1)}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-slate-600 dark:text-zinc-300">
                      {Number(row.commanded_rpm ?? 0).toFixed(1)}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-slate-600 dark:text-zinc-300">
                      {row.pwm_duty ?? 0}%
                    </td>
                    <td className="py-2.5 px-3 font-mono text-slate-700 dark:text-zinc-200">
                      {formatTemp(row.temperature_1 ?? row.temperature)}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-slate-700 dark:text-zinc-200">
                      {formatTemp(row.temperature_2)}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-slate-700 dark:text-zinc-200">
                      {Number(row.vibration_rms ?? 0).toFixed(3)}
                    </td>
                    <td className="py-2.5 px-4 font-mono text-slate-500 dark:text-zinc-400 whitespace-nowrap">
                      {Number(row.acceleration_x ?? 0).toFixed(2)} / {Number(row.acceleration_y ?? 0).toFixed(2)} / {Number(row.acceleration_z ?? 0).toFixed(2)}
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={10} className="py-8 text-center text-slate-400 dark:text-zinc-500">
                    No sensor readings logged in the last 3 hours yet. Waiting for telemetry...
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

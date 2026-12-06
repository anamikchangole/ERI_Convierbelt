import React, { useEffect, useState } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Download, Tag } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { usePreferences } from '../hooks/usePreferences';
import { api, authDownloadUrl } from '../services/api';
import { ChartPoint } from '../types/conveyor';

interface LiveMonitoringPageProps {
  liveHistory: ChartPoint[];
}

const SingleMetricChart: React.FC<{
  title: string;
  subtitle: string;
  data: any[];
  lines: { key: string; name: string; color: string }[];
  unit?: string;
  isDark?: boolean;
}> = ({ title, subtitle, data, lines, unit = '', isDark = false }) => (
  <div className="scada-card p-4">
    <div className="flex items-start justify-between gap-2 mb-2">
      <div>
        <div className="text-xs font-semibold text-slate-800 dark:text-slate-100">{title}</div>
        <div className="text-[11px] text-slate-500 dark:text-zinc-400">{subtitle}</div>
      </div>
      {data.length > 0 && (
        <span className="font-mono text-xs font-medium text-indigo-600 dark:text-indigo-400 shrink-0">
          {Number(data[data.length - 1][lines[0].key] ?? 0).toFixed(2)} {unit}
        </span>
      )}
    </div>
    {data.length > 0 ? (
      <div className="h-44">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data}>
            <CartesianGrid stroke={isDark ? '#27272a' : '#f1f5f9'} vertical={false} />
            <XAxis dataKey="time" tick={{ fontSize: 10, fill: '#64748b' }} axisLine={false} tickLine={false} minTickGap={24} />
            <YAxis tick={{ fontSize: 10, fill: '#64748b' }} axisLine={false} tickLine={false} width={40} />
            <Tooltip
              contentStyle={{
                backgroundColor: isDark ? '#111113' : '#ffffff',
                borderColor: isDark ? '#27272a' : '#e2e8f0',
                borderRadius: '10px',
                fontSize: '11px',
                fontFamily: 'monospace',
                color: isDark ? '#f4f4f5' : '#0f172a',
              }}
            />
            {lines.length > 1 && <Legend wrapperStyle={{ fontSize: '11px' }} />}
            {lines.map((l) => (
              <Line
                key={l.key}
                type="monotone"
                dataKey={l.key}
                name={l.name}
                stroke={l.color}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    ) : (
      <div className="h-44 rounded-xl bg-[#F8F9FD] dark:bg-zinc-900/60 border border-dashed border-slate-200 dark:border-zinc-800 flex items-center justify-center text-[11px] text-slate-400 dark:text-zinc-500">
        No data yet — start Simulator or connect ESP32
      </div>
    )}
  </div>
);

export const LiveMonitoringPage: React.FC<LiveMonitoringPageProps> = ({ liveHistory }) => {
  const { resolvedTheme } = usePreferences();
  const isDark = resolvedTheme === 'dark';
  const [minutes, setMinutes] = useState(15);
  const [modeFilter, setModeFilter] = useState<'ALL' | 'HARDWARE' | 'SIMULATION'>('ALL');
  const [dbRows, setDbRows] = useState<any[]>([]);
  const [labelName, setLabelName] = useState('Normal');
  const [labelStatus, setLabelStatus] = useState<string | null>(null);

  const fetchHistory = async () => {
    try {
      const res = await api.getTelemetryHistory(
        minutes,
        200,
        modeFilter === 'ALL' ? undefined : modeFilter
      );
      const formatted = (res.items || []).map((r: any) => ({
        ...r,
        time: new Date(r.timestamp).toLocaleTimeString([], {
          hour12: false,
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        }),
      }));
      setDbRows(formatted);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    fetchHistory();
    const id = window.setInterval(fetchHistory, 5000);
    return () => clearInterval(id);
  }, [minutes, modeFilter]);

  const chartData = liveHistory.length >= 2 && modeFilter === 'ALL' ? liveHistory : dbRows;

  const handleLabelLatest = async () => {
    if (!dbRows.length) return;
    const latest = dbRows[dbRows.length - 1];
    try {
      await api.labelObservation(latest.id, labelName);
      setLabelStatus(`Saved sample #${latest.id} as '${labelName}' for future AI training.`);
    } catch (e: any) {
      setLabelStatus(`Error: ${e.message}`);
    }
  };

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Live Charts"
        useText="Shows 9 individual graphs for electricity, speed, heat, vibration, and system response time so you can spot changes over time."
        workingText="Draws live readings as they arrive from your ESP32 or Simulator. You can pick the time range (5 min to 24 hours), save the data as an Excel/CSV file, or label a real reading to teach the AI."
      />

      <div className="scada-card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="scada-label mr-1">Show last:</span>
          {[5, 15, 60, 1440].map((m) => (
            <button
              key={m}
              onClick={() => setMinutes(m)}
              className={`px-3 py-1.5 text-xs font-medium rounded-lg transition-colors ${
                minutes === m
                  ? 'bg-slate-900 dark:bg-[#4F39F6] text-white'
                  : 'bg-slate-50 dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 text-slate-600 dark:text-slate-300'
              }`}
            >
              {m === 1440 ? '24 hours' : `${m} min`}
            </button>
          ))}

          <select
            value={modeFilter}
            onChange={(e) => setModeFilter(e.target.value as any)}
            className="scada-input ml-2"
          >
            <option value="ALL">All Data</option>
            <option value="HARDWARE">Real Hardware Only</option>
            <option value="SIMULATION">Test Simulator Only</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select value={labelName} onChange={(e) => setLabelName(e.target.value)} className="scada-input">
            <option>Normal</option>
            <option>Mechanical Overload</option>
            <option>Motor Stall</option>
            <option>Bearing / Imbalance Vibration</option>
            <option>Motor Overheating</option>
            <option>Mechanical Friction</option>
            <option>Sensor Fault</option>
            <option>Cyberattack</option>
          </select>
          <button disabled={!dbRows.length} onClick={handleLabelLatest} className="scada-btn-secondary">
            <Tag className="w-3.5 h-3.5" /> Save &amp; Label Reading
          </button>
          <a href={authDownloadUrl(`/telemetry/export.csv?minutes=${minutes}`)} className="scada-btn-primary">
            <Download className="w-3.5 h-3.5" /> Download CSV
          </a>
        </div>
      </div>

      {labelStatus && (
        <div className="text-xs font-medium text-indigo-700 dark:text-indigo-300 bg-indigo-50 dark:bg-indigo-500/15 border border-indigo-200 dark:border-indigo-500/30 px-4 py-2 rounded-lg">
          {labelStatus}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        <SingleMetricChart isDark={isDark} title="1. Motor Current (Amps)" subtitle="Goes high when belt is too heavy or jammed" data={chartData} lines={[{ key: 'motor_current', name: 'Amps', color: '#d97706' }]} unit="A" />
        <SingleMetricChart isDark={isDark} title="2. Motor Voltage (Volts)" subtitle="Power supply level (should stay near 12V)" data={chartData} lines={[{ key: 'motor_voltage', name: 'Volts', color: '#0284c7' }]} unit="V" />
        <SingleMetricChart isDark={isDark} title="3. Electrical Power (Watts)" subtitle="Total energy used (Volts × Amps)" data={chartData} lines={[{ key: 'motor_power', name: 'Watts', color: '#4f46e5' }]} unit="W" />
        <SingleMetricChart isDark={isDark} title="4. Actual Motor Speed (RPM)" subtitle="True speed measured by the magnet sensor" data={chartData} lines={[{ key: 'actual_rpm', name: 'Actual RPM', color: '#059669' }]} unit="RPM" />
        <SingleMetricChart isDark={isDark} title="5. Target vs Actual Speed" subtitle="A big gap means the motor is struggling" data={chartData} lines={[{ key: 'commanded_rpm', name: 'Target', color: '#94a3b8' }, { key: 'actual_rpm', name: 'Actual', color: '#4f46e5' }]} unit="RPM" />
        <SingleMetricChart isDark={isDark} title="6. Motor Heat (Temperature)" subtitle="Shows if the motor is getting dangerously hot" data={chartData} lines={[{ key: 'temperature', name: 'Temp (°C)', color: '#e11d48' }]} unit="°C" />
        <SingleMetricChart isDark={isDark} title="7. Vibration / Shake Level" subtitle="Spikes mean loose parts, imbalance, or bad bearings" data={chartData} lines={[{ key: 'vibration_rms', name: 'Shake', color: '#dc2626' }]} unit="m/s²" />
        <SingleMetricChart isDark={isDark} title="8. 3-Direction Shake (X / Y / Z)" subtitle="Sideways (X/Y) vs vertical (Z) movement" data={chartData} lines={[{ key: 'acceleration_x', name: 'Left-Right X', color: '#0284c7' }, { key: 'acceleration_y', name: 'Front-Back Y', color: '#d97706' }, { key: 'acceleration_z', name: 'Up-Down Z', color: '#059669' }]} unit="m/s²" />
        <SingleMetricChart isDark={isDark} title="9. AI Check Speed (Latency)" subtitle="How many milliseconds each safety check took" data={chartData} lines={[{ key: 'comm_latency_ms', name: 'Speed (ms)', color: '#7c3aed' }]} unit="ms" />
      </div>
    </div>
  );
};

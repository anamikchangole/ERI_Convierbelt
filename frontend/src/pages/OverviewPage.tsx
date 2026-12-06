import React from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowUpRight, CheckCircle2, Clock, Cpu, FlaskConical, RotateCcw } from 'lucide-react';
import { ConveyorBeltSVG } from '../components/ConveyorBeltSVG';
import { SectionGuide } from '../components/SectionGuide';
import { usePreferences } from '../hooks/usePreferences';
import { api } from '../services/api';
import { ChartPoint, LiveState, NavTab } from '../types/conveyor';

interface OverviewPageProps {
  liveState: LiveState | null;
  history: ChartPoint[];
  mlMetadata: any;
  counts: any;
  onNavigate: (tab: NavTab) => void;
}

const DONUT_COLORS = ['#5B45FF', '#F29F74', '#FCD36A', '#4ADE80', '#60A5FA'];

export const OverviewPage: React.FC<OverviewPageProps> = ({
  liveState,
  history,
  counts,
  onNavigate,
}) => {
  const { formatTemp, resolvedTheme, t: tr } = usePreferences();
  const isDark = resolvedTheme === 'dark';
  const t = liveState?.telemetry;
  const hasTelemetry = Boolean(t);
  const opState = liveState?.operational_state || 'STANDBY';
  const sensors = liveState?.sensor_report?.sensors || [];
  const healthySensors = sensors.filter((s) => s.status === 'HEALTHY').length;

  const barData = history.slice(-8).map((pt, idx) => ({
    slot: pt.time.slice(-5) || `T${idx + 1}`,
    rpm: Number(pt.actual_rpm.toFixed(1)),
  }));

  const probs = liveState?.ai_prediction?.probabilities;
  const donutData = probs
    ? Object.entries(probs)
        .map(([name, val]) => ({ name, value: Number((val * 100).toFixed(1)) }))
        .sort((a, b) => b.value - a.value)
        .slice(0, 5)
    : [];

  const rpmRatio =
    t && t.commanded_rpm > 0 ? Math.round((t.actual_rpm / t.commanded_rpm) * 100) : null;

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Main Dashboard (Overview)"
        useText="Gives you one simple screen to see if your conveyor belt is running smoothly or if there is a mechanical, sensor, or security problem."
        workingText="Reads live sensor numbers from your ESP32 (or the Test Simulator if hardware is not plugged in), checks safety limits, runs the AI brain, and stops the motor automatically if anything goes wrong."
      />

      {/* Simple Page Title & Quick Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl sm:text-[26px] font-bold text-[#18181B] dark:text-white tracking-tight">
            {tr('appName')} · {t?.motor_status || 'STOPPED (WAITING)'}
          </h1>
          <p className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">
            {tr('liveProtectionFor')} <span className="font-semibold text-slate-700 dark:text-zinc-200">CONVEYOR-01</span> · {tr('stateLabel')}:{' '}
            <span
              className={
                opState === 'NORMAL'
                  ? 'text-emerald-600 dark:text-emerald-400 font-semibold'
                  : opState === 'STANDBY'
                  ? 'text-slate-500 font-semibold'
                  : 'text-rose-600 dark:text-rose-400 font-semibold'
              }
            >
              {opState === 'STANDBY' ? 'Ready (Waiting for data)' : opState.replace('_', ' ')}
            </span>
          </p>
        </div>

        <div className="flex items-center gap-2.5 flex-wrap">
          <button
            onClick={() => api.resetAllReadings()}
            className="scada-btn-secondary"
            title="Clear all readings, charts, and incidents back to 0"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Reset to Zero
          </button>
          <button onClick={() => onNavigate('sensorLog')} className="scada-btn-secondary">
            <Clock className="w-3.5 h-3.5" /> {tr('sensorLog')}
          </button>
          <button onClick={() => onNavigate('simulator')} className="scada-btn-primary">
            <FlaskConical className="w-3.5 h-3.5" /> {tr('scenarioSimulator')}
          </button>
        </div>
      </div>

      {/* Row 1: 4 Simple Live Cards + Power Graph */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 grid grid-cols-1 sm:grid-cols-2 gap-4">
          {/* Card 1: Belt Speed */}
          <div className="bento-hero-card p-5 flex flex-col justify-between min-h-[156px]">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-indigo-100">{tr('measuredRpm')}</span>
              <button
                onClick={() => onNavigate('live')}
                className="w-8 h-8 rounded-full bg-white text-[#18181B] flex items-center justify-center shadow-sm hover:scale-105 transition-transform"
                title="See Speed Graph"
              >
                <ArrowUpRight className="w-4 h-4" />
              </button>
            </div>
            <div>
              <div className="flex items-baseline gap-2.5 flex-wrap">
                <span className="text-[28px] font-bold tracking-tight tabular-nums">
                  {hasTelemetry ? `${t!.actual_rpm.toFixed(1)}` : '0.0'}
                </span>
                {rpmRatio !== null && (
                  <span className="px-2 py-0.5 text-[11px] font-semibold rounded-full bg-emerald-400/25 text-emerald-100">
                    {rpmRatio}% of target
                  </span>
                )}
              </div>
              <div className="text-[11px] text-indigo-100/85 mt-2">
                {hasTelemetry
                  ? `Target ${t!.commanded_rpm.toFixed(0)} RPM · Power Level ${t!.pwm_duty}%`
                  : 'How fast the belt motor is spinning right now.'}
              </div>
            </div>
          </div>

          {/* Card 2: Vibration & Shake */}
          <div className="bento-card p-5 flex flex-col justify-between min-h-[156px]">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">Vibration (MPU6500 · {t?.mpu_who_am_i || '0x68'})</span>
              <button onClick={() => onNavigate('live')} className="circle-arrow-light" title="See Vibration Graph">
                <ArrowUpRight className="w-3.5 h-3.5" />
              </button>
            </div>
            <div>
              <div className="flex items-baseline gap-2.5 flex-wrap">
                <span className="scada-value">{hasTelemetry ? `${t!.vibration_rms.toFixed(2)}` : '0.00'}</span>
                <span className="text-xs font-semibold text-slate-400 dark:text-zinc-500">m/s²</span>
                {hasTelemetry && (
                  <span className={t!.vibration_rms > 1.2 ? 'pill-red' : 'pill-green'}>
                    {t!.vibration_rms > 1.2 ? 'High Shake' : 'Smooth'}
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-400 dark:text-zinc-500 mt-2">
                {hasTelemetry
                  ? `Lateral X ${t!.acceleration_x.toFixed(2)} · Y ${t!.acceleration_y.toFixed(2)} m/s²`
                  : 'High vibration indicates loose parts, imbalance, or bearing wear.'}
              </div>
            </div>
          </div>

          {/* Card 3: Temperature */}
          <div className="bento-card p-5 flex flex-col justify-between min-h-[156px]">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">{tr('temperature')}</span>
              <button onClick={() => onNavigate('sensors')} className="circle-arrow-light" title="See Sensors">
                <ArrowUpRight className="w-3.5 h-3.5" />
              </button>
            </div>
            <div>
              <div className="flex items-baseline gap-2.5 flex-wrap">
                <span className="scada-value">{hasTelemetry ? formatTemp(t!.temperature) : formatTemp(0)}</span>
                {hasTelemetry && (
                  <span className={t!.temperature > 60 ? 'pill-red' : 'pill-green'}>
                    {t!.temperature > 60 ? 'Hot' : 'Normal'}
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-400 dark:text-zinc-500 mt-2">
                {hasTelemetry
                  ? t!.temperature_1 != null && t!.temperature_2 != null
                    ? `T1 ${t!.temperature_1.toFixed(1)}°C · T2 ${t!.temperature_2.toFixed(1)}°C · Δ${(t!.temperature_difference ?? Math.abs(t!.temperature_1 - t!.temperature_2)).toFixed(1)}°C`
                    : `DS18B20 probe (${t!.temperature_1_status || 'ACTIVE'})`
                  : 'Dual DS18B20 motor housing probes.'}
              </div>
            </div>
          </div>

          {/* Card 4: AI Health Check */}
          <div className="bento-card p-5 flex flex-col justify-between min-h-[156px]">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">{tr('aiDiagnosis')}</span>
              <button onClick={() => onNavigate('xai')} className="circle-arrow-light" title="See AI Explanation">
                <ArrowUpRight className="w-3.5 h-3.5" />
              </button>
            </div>
            <div>
              <div className="flex items-baseline gap-2 flex-wrap">
                <span className="text-xl font-bold text-[#18181B] dark:text-white tracking-tight truncate">
                  {liveState?.ai_prediction?.predicted_label || 'Standby'}
                </span>
                {liveState?.ai_prediction && (
                  <span className="pill-indigo">
                    {(liveState.ai_prediction.confidence * 100).toFixed(0)}% sure
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-400 dark:text-zinc-500 mt-2">
                {liveState
                  ? `Checked in ${liveState.detection_latency_ms.toFixed(1)} ms`
                  : 'AI verdict on whether operation is normal or faulty.'}
              </div>
            </div>
          </div>
        </div>

        {/* Right 7 cols: Speed Trend Graph */}
        <div className="lg:col-span-7 bento-card p-6 flex flex-col justify-between">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h2 className="text-base font-bold text-[#18181B] dark:text-white">Measured Belt Speed Trend (RPM)</h2>
              <p className="text-[11px] text-slate-400 dark:text-zinc-500">
                Shows actual conveyor shaft speed (RPM) over the last few readings.
              </p>
            </div>
            <button onClick={() => onNavigate('live')} className="circle-arrow-dark" title="All Live Charts">
              <ArrowUpRight className="w-4 h-4" />
            </button>
          </div>

          {barData.length > 0 ? (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={barData} barSize={28}>
                  <CartesianGrid stroke={isDark ? '#27272a' : '#F1F5F9'} vertical={false} />
                  <XAxis dataKey="slot" tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                  <YAxis tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} width={36} />
                  <Tooltip
                    cursor={{ fill: isDark ? '#18181b' : '#F5F6FA', radius: 10 }}
                    contentStyle={{
                      backgroundColor: '#26272B',
                      border: 'none',
                      borderRadius: '999px',
                      padding: '6px 12px',
                      color: '#ffffff',
                      fontSize: '11px',
                      fontWeight: 600,
                    }}
                    itemStyle={{ color: '#ffffff' }}
                    labelStyle={{ display: 'none' }}
                  />
                  <Bar dataKey="rpm" fill="#4F39F6" radius={[10, 10, 10, 10]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-52 rounded-2xl bg-[#F8F9FD] dark:bg-zinc-900/60 border border-dashed border-slate-200 dark:border-zinc-800 flex flex-col items-center justify-center text-center px-4">
              <div className="text-xs font-semibold text-slate-600 dark:text-zinc-300">
                No readings yet (All zeroed)
              </div>
              <div className="text-[11px] text-slate-400 dark:text-zinc-500 mt-1">
                Click <strong>Test in Simulator</strong> above to preview live graphs, or connect your ESP32 hardware.
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Row 2: Problems & Sensors Summary + AI Breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-6 bento-card p-6 flex flex-col justify-between relative">
          <div className="grid grid-cols-2 divide-x divide-slate-100 dark:divide-zinc-800 relative">
            <div className="pr-5 space-y-4">
              <div className="w-9 h-9 rounded-full border border-slate-200/80 dark:border-zinc-800 flex items-center justify-center text-slate-600 dark:text-zinc-300">
                <CheckCircle2 className="w-4 h-4" />
              </div>
              <div>
                <div className="flex items-baseline gap-2">
                  <span className="text-3xl font-bold text-[#18181B] dark:text-white tabular-nums">
                    {counts?.open_incidents ?? 0}
                  </span>
                  <span className="text-sm font-medium text-slate-500 dark:text-zinc-400">{tr('openIncidents')}</span>
                </div>
                <p className="text-xs text-slate-400 mt-1">
                  {tr('totalLogged')}: <span className="text-rose-500 font-semibold">{counts?.total_incidents ?? 0}</span>
                </p>
              </div>
            </div>

            <div className="pl-7 space-y-4">
              <div className="w-9 h-9 rounded-full border border-slate-200/80 dark:border-zinc-800 flex items-center justify-center text-slate-600 dark:text-zinc-300">
                <Cpu className="w-4 h-4" />
              </div>
              <div>
                <div className="flex items-baseline gap-2">
                  <span className="text-3xl font-bold text-[#18181B] dark:text-white tabular-nums">
                    {sensors.length ? `${healthySensors}/${sensors.length}` : '0/4'}
                  </span>
                  <span className="text-sm font-medium text-slate-500 dark:text-zinc-400">{tr('sensorsHealthy')}</span>
                </div>
                <p className="text-xs text-slate-400 mt-1">
                  {tr('idsStatus')}:{' '}
                  <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
                    {!liveState ? 'Ready' : liveState.security_verdict?.detected ? 'Attack Blocked' : 'Safe'}
                  </span>
                </p>
              </div>
            </div>

            <button
              onClick={() => onNavigate('incidents')}
              className="circle-arrow-dark absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 shadow-md"
              title="View Recorded Incidents"
            >
              <ArrowUpRight className="w-4 h-4" />
            </button>
          </div>

          <div className="mt-5 pt-4 border-t border-slate-100 dark:border-zinc-800 text-xs text-slate-600 dark:text-zinc-300">
            <span className="font-semibold text-[#4F39F6] dark:text-indigo-400">{tr('shapInsight')}: </span>
            {liveState?.shap_explanation?.human_explanation ||
              'Once data is running, this box explains in plain English which sensor numbers caused the AI decision.'}
          </div>
        </div>

        <div className="lg:col-span-6 bento-card p-6">
          <div className="flex items-center justify-between mb-2">
            <div>
              <h2 className="text-base font-bold text-[#18181B] dark:text-white">{tr('aiClassDistribution')}</h2>
              <p className="text-[11px] text-slate-400 dark:text-zinc-500">
                Shows how confident the AI is about each condition (Normal vs Faults).
              </p>
            </div>
            <button onClick={() => onNavigate('xai')} className="circle-arrow-dark" title="Open AI Explanation">
              <ArrowUpRight className="w-4 h-4" />
            </button>
          </div>

          {donutData.length > 0 ? (
            <div className="flex flex-col sm:flex-row items-center gap-4">
              <div className="w-44 h-44 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={donutData}
                      dataKey="value"
                      nameKey="name"
                      innerRadius={44}
                      outerRadius={70}
                      paddingAngle={3}
                      strokeWidth={0}
                      isAnimationActive={false}
                    >
                      {donutData.map((_, idx) => (
                        <Cell key={idx} fill={DONUT_COLORS[idx % DONUT_COLORS.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      contentStyle={{
                        backgroundColor: '#26272B',
                        border: 'none',
                        borderRadius: '10px',
                        color: '#fff',
                        fontSize: '11px',
                      }}
                      itemStyle={{ color: '#fff' }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              </div>

              <div className="flex-1 w-full space-y-2">
                {donutData.map((entry, idx) => (
                  <div key={entry.name} className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 text-slate-600 dark:text-zinc-300 truncate">
                      <span
                        className="w-2.5 h-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: DONUT_COLORS[idx % DONUT_COLORS.length] }}
                      />
                      <span className="truncate">{entry.name}</span>
                    </span>
                    <span className="font-mono font-semibold text-slate-800 dark:text-zinc-100">{entry.value}%</span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="h-40 mt-2 rounded-2xl bg-[#F8F9FD] dark:bg-zinc-900/60 border border-dashed border-slate-200 dark:border-zinc-800 flex items-center justify-center text-xs text-slate-400 dark:text-zinc-500">
              Waiting for data to show AI confidence breakdown.
            </div>
          )}
        </div>
      </div>

      {/* Row 3: Live Conveyor Belt Drawing */}
      <ConveyorBeltSVG liveState={liveState} />
    </div>
  );
};

import React, { useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { RefreshCw } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api } from '../services/api';
import { LiveState } from '../types/conveyor';

interface XaiAnalysisPageProps {
  liveState: LiveState | null;
  mlMetadata: any;
  onRefresh: () => void;
}

export const XaiAnalysisPage: React.FC<XaiAnalysisPageProps> = ({
  liveState,
  mlMetadata,
  onRefresh,
}) => {
  const [training, setTraining] = useState(false);

  const ai = liveState?.ai_prediction;
  const shap = liveState?.shap_explanation;
  const det = liveState?.deterministic_evidence;

  const probData = ai
    ? Object.entries(ai.probabilities).map(([name, prob]) => ({
        name,
        prob: Number((prob * 100).toFixed(1)),
      }))
    : [];

  const shapBars = (shap?.top_features || []).map((f) => ({
    name: f.display_name,
    shap_value: f.shap_value,
  }));

  const handleRetrain = async () => {
    setTraining(true);
    try {
      await api.retrainMl(false);
      onRefresh();
    } finally {
      setTraining(false);
    }
  };

  const syn = mlMetadata?.synthetic_validation;
  const hwVal = mlMetadata?.hardware_validation;

  return (
    <div className="space-y-5">
      <SectionGuide
        title="How the AI Thinks (Plain Explanation)"
        useText="Shows you WHY the AI thinks the machine is healthy or has a problem, instead of just guessing silently."
        workingText="The AI checks current, speed, vibration, and heat together. The red bars below show which sensor readings pushed the AI toward flagging a fault, while safety rules always double-check separately."
      />
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="bento-card p-6 space-y-3.5 lg:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold text-[#18181B] dark:text-white">What the AI Sees Right Now</h2>
            <span className="pill-indigo">
              {ai ? `${ai.predicted_label} (${(ai.confidence * 100).toFixed(1)}% sure)` : 'Waiting for Readings'}
            </span>
          </div>
          <p className="text-sm text-slate-700 dark:text-slate-300 leading-relaxed">
            {shap?.human_explanation || 'No live readings yet. Connect the ESP32 or start the Simulator to see why the AI makes each decision.'}
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
            <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-3.5 rounded-2xl">
              <div className="text-slate-500 dark:text-slate-400">Overall Group</div>
              <div className="font-bold text-[#18181B] dark:text-white mt-0.5">{ai?.predicted_category || 'None'}</div>
            </div>
            <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-3.5 rounded-2xl">
              <div className="text-slate-500 dark:text-slate-400">Part Checked</div>
              <div className="font-bold text-[#18181B] dark:text-white mt-0.5">{shap?.affected_component || 'None'}</div>
            </div>
            <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-3.5 rounded-2xl">
              <div className="text-slate-500 dark:text-slate-400">Weird Behaviour Check</div>
              <div className={`font-mono font-bold mt-0.5 ${ai?.is_unknown_anomaly ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400'}`}>
                {ai ? `${ai.anomaly_score} (${ai.is_unknown_anomaly ? 'Unusual' : 'Normal'})` : '0.00'}
              </div>
            </div>
          </div>
          <div className="p-3.5 bg-indigo-50/70 dark:bg-[#4F39F6]/15 border border-indigo-200/60 dark:border-indigo-500/30 rounded-2xl text-xs text-indigo-950 dark:text-indigo-200">
            <span className="font-semibold">Suggested Step: </span>
            {shap?.recommended_action || 'Nothing needed while machine is stopped.'}
          </div>
        </div>

        <div className="bento-card p-6 space-y-3">
          <h2 className="text-base font-bold text-[#18181B] dark:text-white">Hard Safety Rules (Backup)</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Even if AI is unsure, these fixed limits will still stop the motor immediately if exceeded.
          </p>
          <div className="text-xs font-mono bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-3.5 rounded-2xl text-slate-700 dark:text-slate-300 max-h-44 overflow-auto">
            {det && Object.keys(det).length > 0
              ? JSON.stringify(det, null, 2)
              : 'All hard safety checks are clear.'}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bento-card p-6">
          <h3 className="text-base font-bold text-[#18181B] dark:text-white">Which Sensors Influenced the AI Most</h3>
          <p className="text-[11px] text-slate-400 dark:text-zinc-500 mb-3">
            Red bars = sensor reading pushed toward a fault · Violet bars = sensor reading looked healthy
          </p>
          {shapBars.length > 0 ? (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={shapBars} layout="vertical" margin={{ left: 25, right: 20 }}>
                <CartesianGrid stroke="#F1F5F9" horizontal={false} />
                <XAxis type="number" tick={{ fontSize: 10, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                <YAxis type="category" dataKey="name" width={140} tick={{ fontSize: 10, fill: '#64748b' }} axisLine={false} tickLine={false} />
                <ReferenceLine x={0} stroke="#cbd5e1" />
                <Tooltip contentStyle={{ backgroundColor: '#26272B', border: 'none', borderRadius: '10px', color: '#fff', fontSize: '11px' }} itemStyle={{ color: '#fff' }} />
                <Bar dataKey="shap_value" radius={[0, 6, 6, 0]} isAnimationActive={false}>
                  {shapBars.map((entry, idx) => (
                    <Cell key={idx} fill={entry.shap_value >= 0 ? '#F2726F' : '#4F39F6'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          ) : (
            <div className="h-64 rounded-2xl bg-[#F8F9FD] dark:bg-zinc-900/60 border border-dashed border-slate-200 dark:border-zinc-800 flex items-center justify-center text-xs text-slate-400 dark:text-zinc-500">
              Waiting for live readings to draw sensor influence bars
            </div>
          )}
        </div>

        <div className="bento-card p-6">
          <h3 className="text-base font-bold text-[#18181B] dark:text-white">AI Guess Breakdown (%)</h3>
          <p className="text-[11px] text-slate-400 dark:text-zinc-500 mb-3">
            Shows how confident the AI is for each of the 8 machine conditions.
          </p>
          {probData.length > 0 ? (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={probData} layout="vertical" margin={{ left: 25, right: 20 }}>
                <CartesianGrid stroke="#F1F5F9" horizontal={false} />
                <XAxis type="number" domain={[0, 100]} tick={{ fontSize: 10, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                <YAxis type="category" dataKey="name" width={155} tick={{ fontSize: 10, fill: '#64748b' }} axisLine={false} tickLine={false} />
                <Tooltip contentStyle={{ backgroundColor: '#26272B', border: 'none', borderRadius: '10px', color: '#fff', fontSize: '11px' }} itemStyle={{ color: '#fff' }} />
                <Bar dataKey="prob" fill="#4F39F6" radius={[0, 6, 6, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          ) : (
            <div className="h-64 rounded-2xl bg-[#F8F9FD] dark:bg-zinc-900/60 border border-dashed border-slate-200 dark:border-zinc-800 flex items-center justify-center text-xs text-slate-400 dark:text-zinc-500">
              Waiting for live readings to show AI confidence bars
            </div>
          )}
        </div>
      </div>

      <div className="bento-card p-6">
        <h3 className="text-base font-bold text-[#18181B] dark:text-white mb-3">Live Sensor Values vs Safe Normal Range</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-400 border-b border-slate-100 dark:border-zinc-800 text-left uppercase text-[10px] tracking-wider">
                <th className="py-2.5 px-3 font-semibold">Measurement</th>
                <th className="py-2.5 px-3 font-semibold">Measured Now</th>
                <th className="py-2.5 px-3 font-semibold">Normal Safe Range</th>
                <th className="py-2.5 px-3 font-semibold">Check</th>
                <th className="py-2.5 px-3 font-semibold">AI Push</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800 font-mono">
              {(shap?.top_features || []).map((f) => (
                <tr key={f.feature} className="text-slate-700 dark:text-slate-300 hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                  <td className="py-2.5 px-3 font-sans font-semibold text-slate-900 dark:text-white">{f.display_name}</td>
                  <td className="py-2.5 px-3">{f.actual_value}</td>
                  <td className="py-2.5 px-3 text-slate-500">[{f.expected_min}, {f.expected_max}]</td>
                  <td className="py-2.5 px-3">
                    <span className={f.within_expected_range ? 'pill-green' : 'pill-red'}>
                      {f.within_expected_range ? 'Inside Normal' : 'Outside Normal'}
                    </span>
                  </td>
                  <td className={`py-2.5 px-3 font-semibold ${f.shap_value >= 0 ? 'text-rose-600' : 'text-[#4F39F6]'}`}>
                    {f.shap_value >= 0 ? '+' : ''}
                    {f.shap_value}
                  </td>
                </tr>
              ))}
              {(!shap?.top_features || shap.top_features.length === 0) && (
                <tr>
                  <td colSpan={5} className="py-8 text-center font-sans text-slate-400 dark:text-zinc-500">
                    No sensor comparison rows yet while machine is idle.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="bento-card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-bold text-[#18181B] dark:text-white">How Accurate Is the AI Model?</h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Tested cleanly on separate runs · Version {mlMetadata?.model_version || 'v1'}
            </p>
          </div>
          <button disabled={training} onClick={handleRetrain} className="scada-btn-primary">
            <RefreshCw className={`w-3.5 h-3.5 ${training ? 'animate-spin' : ''}`} />
            {training ? 'Training AI...' : 'Train AI Again'}
          </button>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
          <div className="bento-hero-card p-4">
            <div className="text-indigo-100">Overall Accuracy</div>
            <div className="text-xl font-bold mt-1 tabular-nums">
              {syn ? `${(syn.accuracy * 100).toFixed(2)}%` : '-'}
            </div>
          </div>
          <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-4 rounded-[18px]">
            <div className="text-slate-500 dark:text-slate-400">False-Alarm Control</div>
            <div className="text-xl text-[#18181B] dark:text-white font-bold mt-1 tabular-nums">
              {syn ? `${(syn.precision_weighted * 100).toFixed(2)}%` : '-'}
            </div>
          </div>
          <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-4 rounded-[18px]">
            <div className="text-slate-500 dark:text-slate-400">Fault Catch Rate</div>
            <div className="text-xl text-[#18181B] dark:text-white font-bold mt-1 tabular-nums">
              {syn ? `${(syn.recall_weighted * 100).toFixed(2)}%` : '-'}
            </div>
          </div>
          <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-4 rounded-[18px]">
            <div className="text-slate-500 dark:text-slate-400">Balance Score (F1)</div>
            <div className="text-xl text-[#18181B] dark:text-white font-bold mt-1 tabular-nums">
              {syn ? `${(syn.f1_weighted * 100).toFixed(2)}%` : '-'}
            </div>
          </div>
          <div className="bg-[#F8F9FD] dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 p-4 rounded-[18px]">
            <div className="text-slate-500 dark:text-slate-400">Real Hardware Tests</div>
            <div className="font-mono text-xs font-semibold text-amber-700 dark:text-amber-300 mt-2">
              {hwVal?.available
                ? `${(hwVal.accuracy * 100).toFixed(1)}% (${hwVal.sample_count})`
                : '0 real runs yet'}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

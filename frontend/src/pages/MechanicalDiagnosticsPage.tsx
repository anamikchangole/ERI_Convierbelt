import React from 'react';
import { SectionGuide } from '../components/SectionGuide';
import { LiveState } from '../types/conveyor';

export const MechanicalDiagnosticsPage: React.FC<{ liveState: LiveState | null }> = ({ liveState }) => {
  const mech = liveState?.mechanical_diagnosis;
  const t = liveState?.telemetry;
  const hasData = Boolean(t);

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Mechanical Faults (Machine Mechanic)"
        useText="Tells you if the belt or motor has a physical problem—like Motor Overload, Belt Jam, Worn Bearings, High Friction, or Overheating—and which part to check."
        workingText="Never guesses from just one sensor. It looks at Electricity (Amps), Speed (RPM), Shake (Vibration), and Heat (°C) together and requires at least 2 matching clues before naming a fault."
      />

      <div className="scada-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="scada-label">Current Mechanical Condition</div>
            <h2 className="text-lg font-bold text-slate-900 dark:text-white mt-0.5">
              {hasData ? mech?.fault_subtype || 'Normal' : 'Waiting for Data'}
            </h2>
          </div>
          <span className={!hasData ? 'pill-slate' : mech?.fault_detected ? 'pill-red' : 'pill-green'}>
            {hasData ? `RISK: ${mech?.severity || 'NONE'}` : 'STANDBY'}
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div className="bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 p-3.5 rounded-lg">
            <div className="text-slate-500 dark:text-zinc-400">Which Part Has a Problem</div>
            <div className="font-semibold text-slate-900 dark:text-white mt-1">
              {hasData ? mech?.affected_component || 'None (All Good)' : '—'}
            </div>
          </div>
          <div className="bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 p-3.5 rounded-lg">
            <div className="text-slate-500 dark:text-zinc-400">Electricity &amp; Speed Now</div>
            <div className="font-mono font-semibold text-slate-900 dark:text-white mt-1">
              {hasData ? `${t!.motor_current.toFixed(2)} A · ${t!.actual_rpm.toFixed(1)} / ${t!.commanded_rpm.toFixed(1)} RPM` : '0.00 A · 0.0 / 0.0 RPM'}
            </div>
          </div>
          <div className="bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 p-3.5 rounded-lg">
            <div className="text-slate-500 dark:text-zinc-400">Heat &amp; Shake Now</div>
            <div className="font-mono font-semibold text-slate-900 dark:text-white mt-1">
              {hasData ? `${t!.temperature.toFixed(1)} °C · ${t!.vibration_rms.toFixed(3)} m/s²` : '0.0 °C · 0.000 m/s²'}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <div className="bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 p-4 rounded-lg space-y-2">
            <div className="scada-label">Clues Found by Sensors</div>
            {mech?.corroborating_signals?.length ? (
              <ul className="list-disc list-inside font-mono text-amber-700 dark:text-amber-300 space-y-1">
                {mech.corroborating_signals.map((sig, i) => (
                  <li key={i}>{sig}</li>
                ))}
              </ul>
            ) : (
              <div className="text-slate-500 dark:text-zinc-400">
                {hasData ? 'No abnormal sensor clues found.' : 'Start Simulator or connect ESP32 to see clues.'}
              </div>
            )}
          </div>

          <div className="bg-slate-50 dark:bg-zinc-900 border border-slate-200/80 dark:border-zinc-800 p-4 rounded-lg space-y-2">
            <div className="scada-label">Plain Summary &amp; What to Do</div>
            <p className="text-slate-700 dark:text-zinc-300 leading-relaxed">
              {hasData ? mech?.evidence_summary : 'Waiting for live sensor data.'}
            </p>
            <p className="text-indigo-700 dark:text-indigo-400 font-medium">
              Recommended Fix: {hasData ? mech?.recommended_action || 'None needed' : '—'}
            </p>
          </div>
        </div>
      </div>

      <div className="scada-card p-5">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-white mb-1">
          Quick Guide: How Sensors Spot Each Mechanical Problem
        </h3>
        <p className="text-[11px] text-slate-500 dark:text-zinc-400 mb-3">
          Each fault has a unique combination of at least 2 sensor changes.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-500 dark:text-zinc-400 bg-slate-50 dark:bg-zinc-900 border-y border-slate-200 dark:border-zinc-800 text-left">
                <th className="py-2.5 px-3 font-medium">Problem Name</th>
                <th className="py-2.5 px-3 font-medium">Electricity (Amps)</th>
                <th className="py-2.5 px-3 font-medium">Belt Speed (RPM)</th>
                <th className="py-2.5 px-3 font-medium">Shake (Vibration)</th>
                <th className="py-2.5 px-3 font-medium">Heat (Temp)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-zinc-800 text-slate-700 dark:text-zinc-300">
              <tr>
                <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">Motor Overload (Too Heavy)</td>
                <td className="py-2.5 px-3"><span className="pill-amber">High</span></td>
                <td className="py-2.5 px-3"><span className="pill-red">Slows Down (&gt;18%)</span></td>
                <td className="py-2.5 px-3">Normal / Rising</td>
                <td className="py-2.5 px-3">Warming Up</td>
              </tr>
              <tr>
                <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">Motor Stall / Belt Jam</td>
                <td className="py-2.5 px-3"><span className="pill-red">Very High Spike</span></td>
                <td className="py-2.5 px-3"><span className="pill-red">Stopped (&lt; 5 RPM)</span></td>
                <td className="py-2.5 px-3">Sudden Bump</td>
                <td className="py-2.5 px-3">Heats Fast</td>
              </tr>
              <tr>
                <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">Worn Roller Bearings</td>
                <td className="py-2.5 px-3">Slightly High</td>
                <td className="py-2.5 px-3">Slight Drop</td>
                <td className="py-2.5 px-3"><span className="pill-red">Strong Sideways Shake</span></td>
                <td className="py-2.5 px-3">Slowly Rises</td>
              </tr>
              <tr>
                <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">Belt Rubbing / Friction</td>
                <td className="py-2.5 px-3"><span className="pill-amber">High</span></td>
                <td className="py-2.5 px-3">Moderate Drop</td>
                <td className="py-2.5 px-3">Low</td>
                <td className="py-2.5 px-3"><span className="pill-amber">Gets Hot</span></td>
              </tr>
              <tr>
                <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">Belt Slipping on Roller</td>
                <td className="py-2.5 px-3">Normal / Low</td>
                <td className="py-2.5 px-3"><span className="pill-amber">Roller spins faster than belt</span></td>
                <td className="py-2.5 px-3">Low</td>
                <td className="py-2.5 px-3">Needs 2nd Belt Sensor</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

import React from 'react';
import { SectionGuide } from '../components/SectionGuide';
import { LiveState } from '../types/conveyor';

const HEADER_COLORS = ['bg-[#8BA3F8]', 'bg-[#F29F74]', 'bg-[#FCD36A]', 'bg-[#6BE08E]'];

const FRIENDLY_NAMES: Record<string, string> = {
  MPU6500: 'Shake & Vibration Sensor (MPU6500 · 0x68)',
  MPU6050: 'Shake & Vibration Sensor (IMU)',
  DS18B20_1: 'Motor Heat Probe #1 (DS18B20 · GPIO4)',
  DS18B20_2: 'Motor Heat Probe #2 (DS18B20 · GPIO4)',
  DS18B20: 'Motor Heat Sensor (Temperature)',
  A3144: 'Speed Sensor (A3144 Hall · GPIO32)',
};

export const SensorHealthPage: React.FC<{ liveState: LiveState | null }> = ({ liveState }) => {
  const sensors = liveState?.sensor_report?.sensors || [];

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Sensor Health Check"
        useText="Checks if each of the 3 physical sensors on the conveyor is plugged in, communicating properly, and sending realistic numbers (not broken or stuck)."
        workingText="Watches for loose wires, impossible numbers (like 85°C reset errors or missing 9.81 m/s² gravity vector), or frozen readings. If only one sensor is installed for a measurement, it clearly tells you whether a spike might be real or a sensor glitch."
      />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[#18181B] dark:text-white tracking-tight">
            Hardware Sensor Health
          </h1>
          <p className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">
            Individual health card for every sensor module wired to the ESP32.
          </p>
        </div>
        <span className={(liveState?.sensor_report?.fault_count ?? 0) > 0 ? 'pill-red' : liveState ? 'pill-green' : 'pill-slate'}>
          {liveState ? `Broken/Faulty Sensors: ${liveState.sensor_report.fault_count}` : 'Waiting for Data'}
        </span>
      </div>

      {sensors.length === 0 ? (
        <div className="bento-card p-10 text-center text-xs text-slate-500 dark:text-zinc-400">
          No sensor data yet. Connect the ESP32 in <strong>Motor Control</strong> or start the <strong>Test Simulator</strong> to see each sensor&apos;s health.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {sensors.map((s, idx) => {
            const isOk = s.status === 'HEALTHY';
            const headerBg = isOk ? HEADER_COLORS[idx % HEADER_COLORS.length] : 'bg-rose-400';
            return (
              <div key={s.sensor_uid} className="rounded-[22px] overflow-hidden shadow-[0_6px_24px_rgba(15,23,42,0.03)] bg-white dark:bg-[#111113] border border-slate-200/70 dark:border-zinc-800">
                <div className={`${headerBg} px-5 pt-3 pb-5 flex items-center justify-between`}>
                  <span className="font-mono text-xs font-semibold text-slate-900">{s.sensor_uid}</span>
                  <span className={isOk ? 'pill-green bg-white/90' : 'pill-red bg-white/95'}>
                    {isOk ? 'WORKING OK' : s.status}
                  </span>
                </div>
                <div className="-mt-3 bg-white dark:bg-[#111113] rounded-t-[20px] p-5 space-y-3.5">
                  <div className="text-base font-bold text-[#18181B] dark:text-white">
                    {FRIENDLY_NAMES[s.sensor_type] || `${s.sensor_type} · ${s.parameter}`}
                  </div>

                  <div className="grid grid-cols-3 gap-3 text-xs bg-[#F8F9FD] dark:bg-zinc-900 p-3.5 border border-slate-200/60 dark:border-zinc-800 rounded-2xl">
                    <div>
                      <div className="text-[11px] text-slate-500 dark:text-zinc-400">Reading Now</div>
                      <div className="font-mono font-bold text-slate-900 dark:text-white mt-0.5">
                        {s.current_value !== null ? s.current_value.toFixed(2) : 'Missing'}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500 dark:text-zinc-400">Last Good Value</div>
                      <div className="font-mono font-semibold text-slate-700 dark:text-zinc-300 mt-0.5">
                        {s.last_valid_reading !== null ? s.last_valid_reading.toFixed(2) : 'None'}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500 dark:text-zinc-400">Problem Type</div>
                      <div className={`font-mono mt-0.5 truncate ${s.fault_subtype ? 'text-rose-600 dark:text-rose-400 font-semibold' : 'text-slate-500'}`}>
                        {s.fault_subtype || 'None'}
                      </div>
                    </div>
                  </div>

                  {(s.sensor_type === 'MPU6500' || s.sensor_type === 'MPU6050') && liveState?.telemetry && (
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] bg-slate-50/80 dark:bg-zinc-900/70 p-2.5 border border-slate-200/60 dark:border-zinc-800 rounded-xl font-mono">
                      <div>
                        <div className="text-[10px] text-slate-400">Range / 0x1C</div>
                        <div className="text-slate-800 dark:text-zinc-200 font-semibold">
                          ±{liveState.telemetry.mpu_accel_range_g ?? 4}g · {liveState.telemetry.mpu_accel_config_reg || '0x08'}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-400">|Accel| / Base</div>
                        <div className="text-slate-800 dark:text-zinc-200 font-semibold">
                          {(liveState.telemetry.accel_magnitude ?? Math.hypot(
                            liveState.telemetry.acceleration_x,
                            liveState.telemetry.acceleration_y,
                            liveState.telemetry.acceleration_z,
                          )).toFixed(2)} / {(liveState.telemetry.mpu_gravity_baseline ?? 9.81).toFixed(2)}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-400">Cal / Vib State</div>
                        <div className="text-slate-800 dark:text-zinc-200 font-semibold truncate">
                          {liveState.telemetry.mpu_cal_status || 'CALIBRATED'} · {liveState.telemetry.vibration_status || 'IDLE'}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-400">Raw Counts (XYZ)</div>
                        <div className="text-slate-800 dark:text-zinc-200 font-semibold truncate">
                          {liveState.telemetry.raw_accel_x ?? 0},{liveState.telemetry.raw_accel_y ?? 0},{liveState.telemetry.raw_accel_z ?? 0}
                        </div>
                      </div>
                    </div>
                  )}

                  <div className="text-xs text-slate-700 dark:text-zinc-300">
                    <span className="font-semibold text-slate-900 dark:text-white">Check Result: </span>
                    {s.diagnostic_evidence}
                  </div>

                  <div className="text-[11px] text-slate-500 dark:text-zinc-400 pt-2.5 border-t border-slate-100 dark:border-zinc-800">
                    <span className={s.conclusive_distinction ? 'text-emerald-700 dark:text-emerald-400 font-semibold' : 'text-amber-700 dark:text-amber-300 font-semibold'}>
                      {s.conclusive_distinction ? 'Verified: ' : 'Important Note: '}
                    </span>
                    {s.distinction_note}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

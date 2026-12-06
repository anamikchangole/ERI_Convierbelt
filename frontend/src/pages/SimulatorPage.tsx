import React, { useEffect, useState } from 'react';
import { Play, Square, StepForward } from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { api } from '../services/api';

interface SimulatorPageProps {
  simStatus: any;
  onRefresh: () => void;
}

export const SimulatorPage: React.FC<SimulatorPageProps> = ({ simStatus, onRefresh }) => {
  const catalog = simStatus?.catalog || {
    NORMAL: { label: 'Normal Operation', subtypes: [{ id: 'nominal_run', label: 'Nominal Conveyor Run' }] },
    MECHANICAL_FAULT: {
      label: 'Mechanical Fault',
      subtypes: [
        { id: 'motor_overload', label: 'Motor Overload' },
        { id: 'motor_stall', label: 'Motor Stall' },
        { id: 'conveyor_blockage', label: 'Conveyor Blockage' },
        { id: 'bearing_wear', label: 'Suspected Bearing Problems' },
        { id: 'motor_imbalance', label: 'Suspected Motor Imbalance' },
        { id: 'motor_overheating', label: 'Motor Overheating' },
        { id: 'mechanical_friction', label: 'Excessive Mechanical Friction' },
      ],
    },
    SENSOR_FAULT: {
      label: 'Sensor Fault',
      subtypes: [
        { id: 'ds18b20_disconnected', label: 'DS18B20 Disconnected / 85°C Reset' },
        { id: 'ina226_inconsistent', label: 'INA226 Inconsistent Power (P != V*I)' },
        { id: 'mpu6050_disconnected', label: 'MPU6050 Disconnected / Zero Vector' },
        { id: 'a3144_missing_pulses', label: 'A3144 Hall Missing Pulses' },
      ],
    },
    CYBERATTACK: {
      label: 'Cyberattack',
      subtypes: [
        { id: 'unauthorized_command', label: 'Unauthorized Control Request' },
        { id: 'command_manipulation', label: 'Command Manipulation' },
        { id: 'false_data_injection', label: 'False Data Injection (FDI)' },
        { id: 'replay_attempt', label: 'Replay Attempt' },
        { id: 'dos_flood', label: 'Abnormal Comm Rate (DoS)' },
        { id: 'heartbeat_loss', label: 'Heartbeat Loss' },
      ],
    },
  };

  const [scenario, setScenario] = useState<string>('NORMAL');
  const [subtype, setSubtype] = useState<string>('nominal_run');
  const [cmdRpm, setCmdRpm] = useState(100);
  const [loadFactor, setLoadFactor] = useState(1.0);
  const [ambientTemp, setAmbientTemp] = useState(30);
  const [vibMult, setVibMult] = useState(1.0);
  const [voltage, setVoltage] = useState(12.0);

  useEffect(() => {
    if (catalog[scenario]?.subtypes?.length) {
      const valid = catalog[scenario].subtypes.some((s: any) => s.id === subtype);
      if (!valid) {
        setSubtype(catalog[scenario].subtypes[0].id);
      }
    }
  }, [scenario]);

  const paramsPayload = {
    commanded_rpm: cmdRpm,
    load_factor: loadFactor,
    ambient_temp_c: ambientTemp,
    vibration_multiplier: vibMult,
    supply_voltage_v: voltage,
  };

  const handleStart = async () => {
    await api.startSim(scenario, subtype, paramsPayload);
    onRefresh();
  };

  const handleUpdate = async (newScenario = scenario, newSubtype = subtype) => {
    await api.updateSim(newScenario, newSubtype, paramsPayload);
    onRefresh();
  };

  const handleStop = async () => {
    await api.stopSim();
    onRefresh();
  };

  const handleStep = async () => {
    await api.updateSim(scenario, subtype, paramsPayload);
    await api.stepSim();
    onRefresh();
  };

  return (
    <div className="space-y-5">
      <SectionGuide
        title="Practice Simulator (Test Without Real Hardware)"
        useText="Lets you pretend a problem happened (like an overloaded belt, broken wire, or hacker attack) to watch how ConveyorGuard catches it—even when your ESP32 board is not plugged in."
        workingText="Creates fake live sensor numbers on your computer and sends them through the exact same AI, charts, and alarm screen. Your real physical motor stays completely untouched."
      />
      <div className="scada-card p-4 bg-amber-50/70 dark:bg-amber-500/10 border-amber-200 dark:border-amber-500/30 flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs text-amber-950 dark:text-amber-200 max-w-3xl">
          <span className="font-semibold">Safe Practice Mode: </span>
          Everything runs safely inside software so you will never break or overheat the real motor.
        </div>
        <span className={simStatus?.active ? 'pill-amber' : 'pill-slate'}>
          {simStatus?.active ? 'SIMULATOR RUNNING' : 'SIMULATOR STOPPED'}
        </span>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="scada-card p-5 space-y-4">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Step 1: Choose What You Want to Test</h2>

          <div className="grid grid-cols-2 gap-2.5">
            {Object.entries(catalog).map(([key, cfg]: [string, any]) => (
              <button
                key={key}
                onClick={() => setScenario(key)}
                className={`px-3.5 py-2.5 text-xs font-medium rounded-lg border text-left transition-colors ${
                  scenario === key
                    ? 'bg-slate-900 dark:bg-[#4F39F6] border-slate-900 dark:border-[#4F39F6] text-white'
                    : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-zinc-800'
                }`}
              >
                {cfg.label}
              </button>
            ))}
          </div>

          <div>
            <label className="scada-label block mb-1.5">Specific Problem to Simulate</label>
            <select
              value={subtype}
              onChange={(e) => {
                setSubtype(e.target.value);
                if (simStatus?.active) handleUpdate(scenario, e.target.value);
              }}
              className="scada-input w-full"
            >
              {(catalog[scenario]?.subtypes || []).map((st: any) => (
                <option key={st.id} value={st.id}>
                  {st.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap gap-2 pt-1">
            <button
              onClick={handleStart}
              className="px-3.5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-medium rounded-lg inline-flex items-center gap-1.5 shadow-sm"
            >
              <Play className="w-3.5 h-3.5" /> {simStatus?.active ? 'Restart Test' : 'Start Test'}
            </button>
            {simStatus?.active && (
              <button onClick={() => handleUpdate()} className="scada-btn-accent">
                Trigger Problem Now
              </button>
            )}
            <button onClick={handleStep} className="scada-btn-secondary">
              <StepForward className="w-3.5 h-3.5" /> Step 1 Second
            </button>
            <button
              onClick={handleStop}
              className="px-3.5 py-2 bg-red-600 hover:bg-red-500 text-white text-xs font-medium rounded-lg inline-flex items-center gap-1.5 shadow-sm"
            >
              <Square className="w-3.5 h-3.5" /> Stop Test
            </button>
          </div>
        </div>

        <div className="scada-card p-5 space-y-4">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Step 2: Adjust Simulated Belt Conditions</h2>

          {[
            { label: 'Target Belt Speed', val: `${cmdRpm} RPM`, min: 30, max: 175, step: 5, raw: cmdRpm, set: setCmdRpm },
            { label: 'Weight / Load on Belt', val: `${loadFactor.toFixed(2)}x`, min: 0.6, max: 2.5, step: 0.1, raw: loadFactor, set: setLoadFactor },
            { label: 'Extra Shaking / Vibration', val: `${vibMult.toFixed(2)}x`, min: 0.5, max: 3.0, step: 0.1, raw: vibMult, set: setVibMult },
            { label: 'Room Temperature', val: `${ambientTemp} °C`, min: 20, max: 55, step: 1, raw: ambientTemp, set: setAmbientTemp },
            { label: 'Battery / Power Voltage', val: `${voltage.toFixed(1)} V`, min: 9.0, max: 13.5, step: 0.1, raw: voltage, set: setVoltage },
          ].map((ctl) => (
            <div key={ctl.label} className="space-y-1">
              <div className="flex justify-between text-xs text-slate-600 dark:text-slate-300">
                <span>{ctl.label}</span>
                <span className="font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">{ctl.val}</span>
              </div>
              <input
                type="range"
                min={ctl.min}
                max={ctl.max}
                step={ctl.step}
                value={ctl.raw}
                onChange={(e) => ctl.set(Number(e.target.value))}
                className="w-full accent-[#4F39F6]"
              />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

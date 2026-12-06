import React, { useEffect, useState } from 'react';
import {
  Bell,
  Cable,
  Cpu,
  Download,
  Gauge,
  Globe,
  Monitor,
  Moon,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  Sliders,
  Sun,
  Volume2,
} from 'lucide-react';
import { SectionGuide } from '../components/SectionGuide';
import { usePreferences } from '../hooks/usePreferences';
import { LANGUAGE_LABELS, LanguageCode } from '../i18n/translations';
import { api } from '../services/api';

type HmiSection = 'operator' | 'drive' | 'calibration' | 'io' | 'system';

const HmiSwitch: React.FC<{
  checked: boolean;
  onChange: (v: boolean) => void;
}> = ({ checked, onChange }) => (
  <button
    type="button"
    role="switch"
    aria-checked={checked}
    onClick={() => onChange(!checked)}
    className={`relative inline-flex h-5 w-10 shrink-0 rounded-full border-2 border-transparent transition-colors ${
      checked ? 'bg-[#4F39F6]' : 'bg-slate-300 dark:bg-zinc-700'
    }`}
  >
    <span
      className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
        checked ? 'translate-x-5' : 'translate-x-0'
      }`}
    />
  </button>
);

const GPIO_TABLE = [
  { tag: 'TEMP_ONEWIRE_1', module: 'DS18B20 #1', signal: 'DATA', pin: 'GPIO4', bus: 'OneWire Shared Bus (4.7k pull-up)', dir: 'INPUT' },
  { tag: 'TEMP_ONEWIRE_2', module: 'DS18B20 #2', signal: 'DATA', pin: 'GPIO4', bus: 'OneWire Shared Bus (ROM Addressed)', dir: 'INPUT' },
  { tag: 'IMU_SDA', module: 'MPU6500', signal: 'SDA', pin: 'GPIO21', bus: 'I2C 0x68 (WHO_AM_I 0x70)', dir: 'BIDIR' },
  { tag: 'IMU_SCL', module: 'MPU6500', signal: 'SCL', pin: 'GPIO22', bus: 'I2C 0x68 (400 kHz)', dir: 'OUTPUT' },
  { tag: 'HALL_RPM', module: 'A3144', signal: 'OUT', pin: 'GPIO32', bus: 'Hardware ISR (FALLING, 1 PPR)', dir: 'INPUT' },
  { tag: 'DRV_RPWM', module: 'BTS7960', signal: 'RPWM', pin: 'GPIO25', bus: 'LEDC 20 kHz PWM', dir: 'OUTPUT' },
  { tag: 'DRV_LPWM', module: 'BTS7960', signal: 'LPWM', pin: 'GPIO26', bus: 'Held 0V (Unidirectional)', dir: 'OUTPUT' },
  { tag: 'DRV_R_EN', module: 'BTS7960', signal: 'R_EN', pin: 'GPIO27', bus: 'Digital Enable', dir: 'OUTPUT' },
  { tag: 'DRV_L_EN', module: 'BTS7960', signal: 'L_EN', pin: 'GPIO14', bus: 'Digital Enable', dir: 'OUTPUT' },
  { tag: 'IND_RUN', module: 'Green LED', signal: 'RUN', pin: 'GPIO18', bus: 'Digital Indicator', dir: 'OUTPUT' },
  { tag: 'IND_STOP', module: 'Red LED', signal: 'STOP', pin: 'GPIO19', bus: 'Digital Indicator', dir: 'OUTPUT' },
  { tag: 'IND_ALERT', module: 'Yellow LED', signal: 'ALERT', pin: 'GPIO23', bus: 'Digital Indicator', dir: 'OUTPUT' },
  { tag: 'ANN_BUZZER', module: 'Active-HIGH Buzzer', signal: 'CTRL', pin: 'GPIO13', bus: 'Digital HIGH=ON (Configurable Polarity)', dir: 'OUTPUT' },
];

export const SettingsPage: React.FC = () => {
  const { prefs, updatePrefs, resetPrefs, t } = usePreferences();
  const [section, setSection] = useState<HmiSection>('operator');

  const [savedForm, setSavedForm] = useState<any>({
    hall_pulses_per_rev: 1,
    max_safe_rpm: 180,
    min_safe_rpm: 20,
    max_safe_temp_c: 65,
    max_safe_vibration_rms: 1.8,
    heartbeat_timeout_sec: 5.0,
    buzzer_active_high: true,
    demo_speed_reduction_factor: 0.65,
    min_start_duty_pct: 85,
    kickstart_duration_ms: 600,
    min_running_duty_pct: 50,
    max_running_duty_pct: 95,
    standalone_target_rpm: 120,
    redundant_sensors_json: {
      ds18b20_count: 2,
      mpu6050_count: 1,
      independent_belt_rpm_sensor: false,
    },
  });
  const [form, setForm] = useState<any>(savedForm);
  const [statusBanner, setStatusBanner] = useState<{ ok: boolean; msg: string } | null>(null);
  const [retraining, setRetraining] = useState(false);
  const [mlMeta, setMlMeta] = useState<any>(null);

  useEffect(() => {
    api.getCalibration().then((res) => {
      setSavedForm(res);
      setForm(res);
    }).catch(() => {});
    api.getMlMetrics().then((res) => setMlMeta(res)).catch(() => {});
  }, []);

  const isDirty = JSON.stringify(form) !== JSON.stringify(savedForm);

  const handleSave = async () => {
    try {
      const res = await api.updateCalibration(form);
      setSavedForm(form);
      setStatusBanner({
        ok: true,
        msg: res.hardware_sync
          ? `Parameters written & synced to ESP32 (${res.hardware_sync.status})`
          : 'Controller parameters saved to MongoDB.',
      });
    } catch (e: any) {
      setStatusBanner({ ok: false, msg: e.message || 'Failed to save parameters.' });
    }
  };

  const handleRevert = () => {
    setForm(savedForm);
    setStatusBanner({ ok: true, msg: 'Unsaved setpoint edits reverted.' });
  };

  const handleRetrain = async (regenerate: boolean) => {
    setRetraining(true);
    try {
      const meta = await api.retrainMl(regenerate);
      setMlMeta(meta);
      setStatusBanner({
        ok: true,
        msg: `Model ${meta.model_version} trained (${(meta.synthetic_validation.accuracy * 100).toFixed(2)}% synthetic acc)`,
      });
    } finally {
      setRetraining(false);
    }
  };

  const handleExport = () => {
    const blob = new Blob([JSON.stringify({ calibration: form, preferences: prefs }, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'conveyorguard_hmi_parameters.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  const sections: { id: HmiSection; code: string; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { id: 'operator', code: '01', label: 'Screen & Language', icon: Monitor },
    { id: 'drive', code: '02', label: 'Motor & Safety Limits', icon: ShieldCheck },
    { id: 'calibration', code: '03', label: 'Sensor Calibration', icon: Gauge },
    { id: 'io', code: '04', label: 'Wire Pinout Guide', icon: Cable },
    { id: 'system', code: '05', label: 'AI & Reset', icon: Cpu },
  ];

  const driveRegisters = [
    {
      tag: 'DRV_MAX_RPM',
      label: 'Fastest Safe Belt Speed',
      key: 'max_safe_rpm',
      step: '5',
      unit: 'RPM',
      def: '180.0',
      note: 'Motor will not be allowed to run faster than this speed',
    },
    {
      tag: 'DRV_MIN_RPM',
      label: 'Slowest Safe Belt Speed',
      key: 'min_safe_rpm',
      step: '1',
      unit: 'RPM',
      def: '20.0',
      note: 'Slowest running speed before motor risks stalling',
    },
    {
      tag: 'PROT_MAX_TEMP',
      label: 'Maximum Safe Motor Heat',
      key: 'max_safe_temp_c',
      step: '1',
      unit: '°C',
      def: '65.0',
      note: 'Stops motor automatically if motor housing gets hotter than this',
    },
    {
      tag: 'PROT_MAX_VIB',
      label: 'Maximum Safe Shaking',
      key: 'max_safe_vibration_rms',
      step: '0.1',
      unit: 'm/s²',
      def: '1.80',
      note: 'Stops motor if vibration shakes harder than this limit',
    },
    {
      tag: 'COMM_WDT_HB',
      label: 'USB Connection Timeout',
      key: 'heartbeat_timeout_sec',
      step: '0.5',
      unit: 'sec',
      def: '5.0',
      note: 'Stops motor safely if computer disconnects for this long',
    },
  ];

  return (
    <div className="space-y-4">
      <SectionGuide
        title="Settings & Machine Limits (Control Console)"
        useText="Lets you change Dark/Light mode, language (English, Marathi, Hindi), safety limits (when to auto-stop the motor), wire connections, or reset all numbers to zero."
        workingText="Screen colors & language save immediately on this device. Safety limits save to the database and send straight to the ESP32 chip when connected."
      />
      {/* Industrial HMI Header Command Bar */}
      <div className="bento-card p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3.5">
          <div className="w-10 h-10 rounded-xl bg-[#26272B] dark:bg-zinc-800 text-white flex items-center justify-center">
            <Sliders className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2.5 flex-wrap">
              <h1 className="text-lg font-bold text-slate-900 dark:text-white tracking-tight">
                {t('settingsTitle')} · Machine Setup
              </h1>
              <span className="pill-slate font-mono">Board: ESP32</span>
              <span className={isDirty ? 'pill-amber font-mono' : 'pill-green font-mono'}>
                {isDirty ? 'UNSAVED EDITS' : 'ALL SAVED'}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">
              Belt <span className="font-mono font-semibold">CONVEYOR-01</span> · Change look, language, safety cutoffs, and resets
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isDirty && (
            <button type="button" onClick={handleRevert} className="scada-btn-secondary">
              <RotateCcw className="w-3.5 h-3.5" /> Revert
            </button>
          )}
          <button type="button" onClick={handleExport} className="scada-btn-secondary">
            <Download className="w-3.5 h-3.5" /> {t('exportSettings')}
          </button>
          <button type="button" onClick={handleSave} className="scada-btn-accent">
            <Save className="w-3.5 h-3.5" /> {t('saveSync')}
          </button>
        </div>
      </div>

      {statusBanner && (
        <div
          className={`px-4 py-2.5 rounded-xl border text-xs font-semibold flex items-center justify-between ${
            statusBanner.ok
              ? 'bg-emerald-50 dark:bg-emerald-500/15 border-emerald-200 dark:border-emerald-500/30 text-emerald-700 dark:text-emerald-300'
              : 'bg-rose-50 dark:bg-rose-500/15 border-rose-200 dark:border-rose-500/30 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{statusBanner.msg}</span>
          <button onClick={() => setStatusBanner(null)} className="underline text-[11px]">
            Dismiss
          </button>
        </div>
      )}

      {/* Classic Industrial HMI Split Workspace: Left Parameter Tree + Right Register Panel */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left HMI Category Menu */}
        <div className="lg:col-span-3 bento-card p-3 space-y-1">
          <div className="px-3 py-1.5 text-[10px] font-bold uppercase tracking-widest text-slate-400 dark:text-zinc-500">
            Setting Groups
          </div>
          {sections.map((s) => {
            const Icon = s.icon;
            const active = section === s.id;
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => setSection(s.id)}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold transition-all ${
                  active
                    ? 'bg-[#26272B] dark:bg-white text-white dark:text-black shadow-sm'
                    : 'text-slate-600 dark:text-zinc-300 hover:bg-slate-100 dark:hover:bg-zinc-900'
                }`}
              >
                <span className="flex items-center gap-2.5 truncate">
                  <Icon className="w-4 h-4 shrink-0" />
                  <span className="truncate">{s.label}</span>
                </span>
                <span
                  className={`font-mono text-[10px] ${
                    active ? 'text-slate-300 dark:text-zinc-600' : 'text-slate-400 dark:text-zinc-500'
                  }`}
                >
                  {s.code}
                </span>
              </button>
            );
          })}

          {/* Compact Envelope Telemetry Summary inside HMI Tree */}
          <div className="mt-3 pt-3 border-t border-slate-100 dark:border-zinc-800 px-2 space-y-2 text-[11px]">
            <div className="flex justify-between text-slate-500 dark:text-zinc-400">
              <span>Max Safe Speed</span>
              <span className="font-mono font-semibold text-slate-800 dark:text-zinc-200">{form.max_safe_rpm} RPM</span>
            </div>
            <div className="flex justify-between text-slate-500 dark:text-zinc-400">
              <span>Max Safe Temp</span>
              <span className="font-mono font-semibold text-slate-800 dark:text-zinc-200">{form.max_safe_temp_c} °C</span>
            </div>
            <div className="flex justify-between text-slate-500 dark:text-zinc-400">
              <span>Auto-Watchdog</span>
              <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">8.0 s Active</span>
            </div>
          </div>
        </div>

        {/* Right HMI Register Content */}
        <div className="lg:col-span-9 space-y-4">
          {/* 01: OPERATOR & DISPLAY */}
          {section === 'operator' && (
            <div className="bento-card overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800 flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                    01 · {t('appearanceTitle')}
                  </h2>
                  <p className="text-[11px] text-slate-500 dark:text-zinc-400">{t('appearanceSub')}</p>
                </div>
                <button type="button" onClick={resetPrefs} className="scada-btn-secondary">
                  <RotateCcw className="w-3.5 h-3.5" /> {t('resetDefaults')}
                </button>
              </div>

              <div className="divide-y divide-slate-100 dark:divide-zinc-800 text-xs">
                {/* Theme Row */}
                <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white">{t('colorTheme')}</div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Switch between bright white, pure black dark mode, or follow your computer theme
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {[
                      { id: 'light', label: t('light'), icon: Sun },
                      { id: 'dark', label: t('dark'), icon: Moon },
                      { id: 'system', label: t('system'), icon: Monitor },
                    ].map((opt) => {
                      const Icon = opt.icon;
                      const active = prefs.theme === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => updatePrefs({ theme: opt.id as any })}
                          className={`px-3.5 py-2 rounded-xl border text-xs font-semibold flex items-center gap-1.5 transition-all ${
                            active
                              ? 'bg-[#26272B] dark:bg-white border-transparent text-white dark:text-black'
                              : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300'
                          }`}
                        >
                          <Icon className="w-3.5 h-3.5" /> {opt.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Language Row */}
                <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white flex items-center gap-1.5">
                      <Globe className="w-3.5 h-3.5 text-[#4F39F6]" /> {t('languageLabel')}
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Changes menus and labels right away into English, Marathi, or Hindi
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {(['en', 'mr', 'hi'] as LanguageCode[]).map((code) => (
                      <button
                        key={code}
                        type="button"
                        onClick={() => updatePrefs({ language: code })}
                        className={`px-3.5 py-2 rounded-xl border text-xs font-semibold transition-all ${
                          prefs.language === code
                            ? 'bg-[#4F39F6] border-[#4F39F6] text-white'
                            : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300'
                        }`}
                      >
                        {LANGUAGE_LABELS[code]}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Density & Temperature */}
                <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white">{t('densityLabel')}</div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Make cards bigger (Comfortable) or tighter to fit more on screen (Compact)
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {[
                      { id: 'comfortable', label: t('comfortable') },
                      { id: 'compact', label: t('compact') },
                    ].map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => updatePrefs({ density: opt.id as any })}
                        className={`px-3.5 py-2 rounded-xl border text-xs font-semibold ${
                          prefs.density === opt.id
                            ? 'bg-[#26272B] dark:bg-white border-transparent text-white dark:text-black'
                            : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white">{t('tempUnitLabel')}</div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Choose °C (Celsius) or °F (Fahrenheit) for motor temperature numbers
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {[
                      { id: 'C', label: 'Celsius (°C)' },
                      { id: 'F', label: 'Fahrenheit (°F)' },
                    ].map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => updatePrefs({ tempUnit: opt.id as any })}
                        className={`px-3.5 py-2 rounded-xl border text-xs font-semibold ${
                          prefs.tempUnit === opt.id
                            ? 'bg-[#26272B] dark:bg-white border-transparent text-white dark:text-black'
                            : 'bg-slate-50 dark:bg-zinc-900 border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Switch Rows */}
                <div className="px-5 py-3.5 flex items-center justify-between gap-4">
                  <div className="flex items-center gap-2.5">
                    <Volume2 className="w-4 h-4 text-[#4F39F6]" />
                    <div>
                      <div className="font-semibold text-slate-900 dark:text-white">{t('audibleAlarm')}</div>
                      <div className="text-[11px] text-slate-500 dark:text-zinc-400">Play a beep sound when a serious fault happens</div>
                    </div>
                  </div>
                  <HmiSwitch checked={prefs.audibleAlerts} onChange={(v) => updatePrefs({ audibleAlerts: v })} />
                </div>

                <div className="px-5 py-3.5 flex items-center justify-between gap-4">
                  <div className="flex items-center gap-2.5">
                    <Bell className="w-4 h-4 text-[#4F39F6]" />
                    <div>
                      <div className="font-semibold text-slate-900 dark:text-white">{t('faultBanners')}</div>
                      <div className="text-[11px] text-slate-500 dark:text-zinc-400">Show an alert bar at the top when a problem occurs</div>
                    </div>
                  </div>
                  <HmiSwitch checked={prefs.toastNotifications} onChange={(v) => updatePrefs({ toastNotifications: v })} />
                </div>

                <div className="px-5 py-3.5 flex items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white">{t('expandSidebar')}</div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">Keep the left menu wide with full page names visible</div>
                  </div>
                  <HmiSwitch
                    checked={prefs.sidebarDefaultExpanded}
                    onChange={(v) => updatePrefs({ sidebarDefaultExpanded: v })}
                  />
                </div>

                <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-white">{t('chartBufferLabel')}</div>
                    <div className="text-[11px] text-slate-500 dark:text-zinc-400">How many recent seconds of readings to keep on live graphs</div>
                  </div>
                  <select
                    value={prefs.chartBufferSize}
                    onChange={(e) => updatePrefs({ chartBufferSize: Number(e.target.value) })}
                    className="scada-input w-48"
                  >
                    <option value={60}>60 samples (~2 min)</option>
                    <option value={180}>180 samples (~6 min)</option>
                    <option value={300}>300 samples (~10 min)</option>
                  </select>
                </div>
              </div>
            </div>
          )}

          {/* 02: DRIVE & SAFETY LIMITS REGISTER TABLE */}
          {section === 'drive' && (
            <div className="space-y-4">
              <div className="bento-card overflow-hidden">
                <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      02 · Motor &amp; Auto-Stop Safety Limits
                    </h2>
                    <p className="text-[11px] text-slate-500 dark:text-zinc-400">
                      If speed, heat, or vibration crosses these numbers, the ESP32 stops the motor right away—even if the computer disconnects.
                    </p>
                  </div>
                  <span className="pill-indigo font-mono">Max Speed: {form.max_safe_rpm} RPM</span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="bg-slate-50 dark:bg-zinc-900 text-slate-500 dark:text-zinc-400 border-b border-slate-200/80 dark:border-zinc-800 text-left uppercase text-[10px] tracking-wider">
                        <th className="py-2.5 px-4 font-semibold">Register Tag</th>
                        <th className="py-2.5 px-4 font-semibold">Parameter Description</th>
                        <th className="py-2.5 px-4 font-semibold">Setpoint</th>
                        <th className="py-2.5 px-4 font-semibold">Unit</th>
                        <th className="py-2.5 px-4 font-semibold">Default</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
                      {driveRegisters.map((reg) => (
                        <tr key={reg.tag} className="hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                          <td className="py-3 px-4 font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">
                            {reg.tag}
                          </td>
                          <td className="py-3 px-4">
                            <div className="font-semibold text-slate-900 dark:text-white">{reg.label}</div>
                            <div className="text-[11px] text-slate-500 dark:text-zinc-400">{reg.note}</div>
                          </td>
                          <td className="py-3 px-4">
                            <input
                              type="number"
                              step={reg.step}
                              value={form[reg.key] ?? 0}
                              onChange={(e) => setForm({ ...form, [reg.key]: Number(e.target.value) })}
                              className="w-28 bg-white dark:bg-black border border-slate-200 dark:border-zinc-700 focus:border-[#4F39F6] focus:outline-none px-2.5 py-1.5 rounded-lg font-mono text-xs font-bold text-slate-900 dark:text-white tabular-nums"
                            />
                          </td>
                          <td className="py-3 px-4 font-mono text-slate-600 dark:text-zinc-300">{reg.unit}</td>
                          <td className="py-3 px-4 font-mono text-slate-400 dark:text-zinc-500">{reg.def}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="bento-card p-5">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-zinc-400 mb-3">
                  Built-In Hardware Safety Locks (Always On)
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  {[
                    { bit: 'SAFE_START', state: 'ACTIVE', desc: 'Motor stays locked OFF when power turns on or if a sensor wire is loose.' },
                    { bit: 'LOCK_AFTER_FAULT', state: 'ACTIVE', desc: 'After a trip, you must clear the fault first before starting the motor again.' },
                    { bit: 'AUTO_CUTOFF', state: 'ACTIVE', desc: 'Stops the motor on its own inside the ESP32 even if USB cable unplugs.' },
                  ].map((item) => (
                    <div key={item.bit} className="p-3.5 rounded-xl bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-bold text-slate-900 dark:text-white">{item.bit}</span>
                        <span className="pill-green font-mono">{item.state}</span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-zinc-400">{item.desc}</p>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 03: SENSOR CALIBRATION */}
          {section === 'calibration' && (
            <div className="space-y-4">
              <div className="bento-card overflow-hidden">
                <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      03 · Sensor Calibration (Match Your Parts)
                    </h2>
                    <p className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Configure how many magnets are mounted on the drive shaft for the A3144 Hall speed sensor.
                    </p>
                  </div>
                  <span className="pill-green font-mono">{form.hall_pulses_per_rev} PPR</span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="bg-slate-50 dark:bg-zinc-900 text-slate-500 dark:text-zinc-400 border-b border-slate-200/80 dark:border-zinc-800 text-left uppercase text-[10px] tracking-wider">
                        <th className="py-2.5 px-4 font-semibold">Register</th>
                        <th className="py-2.5 px-4 font-semibold">Description</th>
                        <th className="py-2.5 px-4 font-semibold">Value</th>
                        <th className="py-2.5 px-4 font-semibold">Unit</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
                      <tr>
                        <td className="py-3 px-4 font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">HALL_PPR</td>
                        <td className="py-3 px-4 font-semibold text-slate-900 dark:text-white">A3144 Magnets / Pulses per Revolution</td>
                        <td className="py-3 px-4">
                          <input
                            type="number"
                            step="1"
                            value={form.hall_pulses_per_rev}
                            onChange={(e) => setForm({ ...form, hall_pulses_per_rev: Number(e.target.value) })}
                            className="w-28 bg-white dark:bg-black border border-slate-200 dark:border-zinc-700 px-2.5 py-1.5 rounded-lg font-mono text-xs font-bold text-slate-900 dark:text-white"
                          />
                        </td>
                        <td className="py-3 px-4 font-mono">PPR</td>
                      </tr>
                      <tr>
                        <td className="py-3 px-4 font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">DEMO_SPD_RED</td>
                        <td className="py-3 px-4 font-semibold text-slate-900 dark:text-white">Bounded Mechanical Demo Speed Factor (0.30–0.90)</td>
                        <td className="py-3 px-4">
                          <input
                            type="number"
                            step="0.05"
                            min="0.30"
                            max="0.90"
                            value={form.demo_speed_reduction_factor ?? 0.65}
                            onChange={(e) => setForm({ ...form, demo_speed_reduction_factor: Number(e.target.value) })}
                            className="w-28 bg-white dark:bg-black border border-slate-200 dark:border-zinc-700 px-2.5 py-1.5 rounded-lg font-mono text-xs font-bold text-slate-900 dark:text-white"
                          />
                        </td>
                        <td className="py-3 px-4 font-mono">ratio</td>
                      </tr>
                      {[
                        { tag: 'MIN_START_DUTY', desc: 'Breakaway Kickstart Duty (25–95%)', key: 'min_start_duty_pct', def: 85, min: 25, max: 95, step: 5, unit: '%' },
                        { tag: 'KICKSTART_MS', desc: 'Kickstart Breakaway Duration (0–1000 ms)', key: 'kickstart_duration_ms', def: 600, min: 0, max: 1000, step: 50, unit: 'ms' },
                        { tag: 'MIN_RUN_DUTY', desc: 'Calibrated Minimum Running Duty (20–85%)', key: 'min_running_duty_pct', def: 50, min: 20, max: 85, step: 5, unit: '%' },
                        { tag: 'MAX_RUN_DUTY', desc: 'Calibrated Maximum Running Duty (40–100%)', key: 'max_running_duty_pct', def: 95, min: 40, max: 100, step: 5, unit: '%' },
                        { tag: 'STANDALONE_RPM', desc: 'Default Standalone Continuous Speed (20–250 RPM)', key: 'standalone_target_rpm', def: 120, min: 20, max: 250, step: 5, unit: 'RPM' },
                      ].map((row) => (
                        <tr key={row.tag}>
                          <td className="py-3 px-4 font-mono font-semibold text-[#4F39F6] dark:text-indigo-400">{row.tag}</td>
                          <td className="py-3 px-4 font-semibold text-slate-900 dark:text-white">{row.desc}</td>
                          <td className="py-3 px-4">
                            <input
                              type="number"
                              step={row.step}
                              min={row.min}
                              max={row.max}
                              value={form[row.key] ?? row.def}
                              onChange={(e) => setForm({ ...form, [row.key]: Number(e.target.value) })}
                              className="w-28 bg-white dark:bg-black border border-slate-200 dark:border-zinc-700 px-2.5 py-1.5 rounded-lg font-mono text-xs font-bold text-slate-900 dark:text-white"
                            />
                          </td>
                          <td className="py-3 px-4 font-mono">{row.unit}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="bento-card overflow-hidden">
                <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800">
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                    Optional Backup Sensors (Turn On If Installed)
                  </h3>
                </div>
                <div className="divide-y divide-slate-100 dark:divide-zinc-800 text-xs">
                  {[
                    {
                      label: 'Dual DS18B20 Temperature Probes',
                      desc: 'Cross-validates two OneWire probes to isolate sensor drift vs real heating',
                      checked: (form.redundant_sensors_json?.ds18b20_count || 1) > 1,
                      toggle: (c: boolean) =>
                        setForm({
                          ...form,
                          redundant_sensors_json: { ...form.redundant_sensors_json, ds18b20_count: c ? 2 : 1 },
                        }),
                    },
                    {
                      label: 'Active-HIGH Buzzer Polarity (GPIO13)',
                      desc: 'HIGH = Buzzer ON (default for wired hardware); turn OFF for Active-LOW modules',
                      checked: form.buzzer_active_high !== false,
                      toggle: (c: boolean) => setForm({ ...form, buzzer_active_high: c }),
                    },
                    {
                      label: 'Dual MPU6500/MPU6050 Accelerometers',
                      desc: 'Cross-checks vibration RMS on motor and idle roller housings',
                      checked: (form.redundant_sensors_json?.mpu6050_count || 1) > 1,
                      toggle: (c: boolean) =>
                        setForm({
                          ...form,
                          redundant_sensors_json: { ...form.redundant_sensors_json, mpu6050_count: c ? 2 : 1 },
                        }),
                    },
                    {
                      label: 'Independent Belt-Speed Sensor',
                      desc: 'Enables conclusive Belt Slippage diagnosis (Drive RPM vs Belt RPM)',
                      checked: Boolean(form.redundant_sensors_json?.independent_belt_rpm_sensor),
                      toggle: (c: boolean) =>
                        setForm({
                          ...form,
                          redundant_sensors_json: { ...form.redundant_sensors_json, independent_belt_rpm_sensor: c },
                        }),
                    },
                  ].map((row) => (
                    <div key={row.label} className="px-5 py-3.5 flex items-center justify-between gap-4">
                      <div>
                        <div className="font-semibold text-slate-900 dark:text-white">{row.label}</div>
                        <div className="text-[11px] text-slate-500 dark:text-zinc-400">{row.desc}</div>
                      </div>
                      <HmiSwitch checked={row.checked} onChange={row.toggle} />
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 04: HARDWARE I/O PINOUT */}
          {section === 'io' && (
            <div className="bento-card overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800 flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                    04 · Which Wire Goes to Which ESP32 Pin
                  </h2>
                  <p className="text-[11px] text-slate-500 dark:text-zinc-400">
                    Fixed wiring map so you know exactly where to plug every sensor and the motor driver.
                  </p>
                </div>
                <span className="pill-slate font-mono">13 SIGNALS MAPPED</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-zinc-900 text-slate-500 dark:text-zinc-400 border-b border-slate-200/80 dark:border-zinc-800 text-left uppercase text-[10px] tracking-wider">
                      <th className="py-2.5 px-4 font-semibold">I/O Tag</th>
                      <th className="py-2.5 px-4 font-semibold">Component</th>
                      <th className="py-2.5 px-4 font-semibold">Signal</th>
                      <th className="py-2.5 px-4 font-semibold">ESP32 GPIO</th>
                      <th className="py-2.5 px-4 font-semibold">Interface / Bus</th>
                      <th className="py-2.5 px-4 font-semibold">Dir</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-zinc-800">
                    {GPIO_TABLE.map((row) => (
                      <tr key={row.tag} className="hover:bg-slate-50/70 dark:hover:bg-zinc-900/50">
                        <td className="py-2.5 px-4 font-mono font-semibold text-slate-800 dark:text-zinc-200">{row.tag}</td>
                        <td className="py-2.5 px-4 font-semibold text-slate-900 dark:text-white">{row.module}</td>
                        <td className="py-2.5 px-4 text-slate-600 dark:text-zinc-300">{row.signal}</td>
                        <td className="py-2.5 px-4 font-mono font-bold text-[#4F39F6] dark:text-indigo-400">{row.pin}</td>
                        <td className="py-2.5 px-4 text-slate-500 dark:text-zinc-400">{row.bus}</td>
                        <td className="py-2.5 px-4">
                          <span className={row.dir === 'INPUT' ? 'pill-indigo' : 'pill-slate'}>{row.dir}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 05: AI & SYSTEM MAINTENANCE */}
          {section === 'system' && (
            <div className="space-y-4">
              <div className="bento-card p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      05 · {t('aiMaintenance')}
                    </h2>
                    <p className="text-[11px] text-slate-500 dark:text-zinc-400">
                      Retrain the fault-detection AI or wipe all saved sensor readings &amp; history back to 0.
                    </p>
                  </div>
                  <span className="pill-green font-mono">{mlMeta?.model_version || 'READY'}</span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                  <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                    <div className="text-slate-500 dark:text-zinc-400">Synthetic Validation</div>
                    <div className="font-mono text-lg font-bold text-slate-900 dark:text-white mt-0.5">
                      {mlMeta?.synthetic_validation
                        ? `${(mlMeta.synthetic_validation.accuracy * 100).toFixed(2)}%`
                        : '-'}
                    </div>
                  </div>
                  <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                    <div className="text-slate-500 dark:text-zinc-400">Physical HW Samples</div>
                    <div className="font-mono text-lg font-bold text-slate-900 dark:text-white mt-0.5">
                      {mlMeta?.hardware_validation?.sample_count ?? 0}
                    </div>
                  </div>
                  <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-zinc-900 border border-slate-200/70 dark:border-zinc-800">
                    <div className="text-slate-500 dark:text-zinc-400">Explainability Engine</div>
                    <div className="font-mono text-sm font-bold text-[#4F39F6] dark:text-indigo-400 mt-1.5">
                      SHAP TreeExplainer
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2.5">
                  <button
                    type="button"
                    disabled={retraining}
                    onClick={() => handleRetrain(false)}
                    className="scada-btn-primary"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${retraining ? 'animate-spin' : ''}`} />
                    {t('retrainCurrent')}
                  </button>
                  <button
                    type="button"
                    disabled={retraining}
                    onClick={() => handleRetrain(true)}
                    className="scada-btn-secondary"
                  >
                    {t('retrainRegen')}
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      const res = await api.resetAllReadings();
                      setStatusBanner({ ok: true, msg: res.detail });
                    }}
                    className="px-4 py-2 bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold rounded-full transition-colors inline-flex items-center gap-1.5 shadow-sm"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> Zero Reset All Readings
                  </button>
                </div>
              </div>

              <div className="bento-card overflow-hidden">
                <div className="px-5 py-3.5 border-b border-slate-100 dark:border-zinc-800">
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                    System Connection &amp; Storage Info
                  </h3>
                </div>
                <div className="divide-y divide-slate-100 dark:divide-zinc-800 text-xs">
                  {[
                    ['USB Hardware Link', 'USB Cable · 115200 speed (/dev/cu.*)'],
                    ['Data & Security Check', 'JSON + Message Counter + Digital Seal (HMAC)'],
                    ['Optional Wi-Fi Link', 'MQTT Encrypted (Port 8883, optional)'],
                    ['Database', 'MongoDB (Local or MongoDB Atlas)'],
                  ].map(([k, v]) => (
                    <div key={k} className="px-5 py-3 flex items-center justify-between">
                      <span className="text-slate-500 dark:text-zinc-400">{k}</span>
                      <span className="font-mono font-semibold text-slate-900 dark:text-white">{v}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

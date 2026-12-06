import React from 'react';
import { usePreferences } from '../hooks/usePreferences';
import { LiveState } from '../types/conveyor';

interface ConveyorBeltSVGProps {
  liveState: LiveState | null;
}

export const ConveyorBeltSVG: React.FC<ConveyorBeltSVGProps> = ({ liveState }) => {
  const { resolvedTheme, t } = usePreferences();
  const isDark = resolvedTheme === 'dark';

  const hasData = Boolean(liveState?.telemetry);
  const actualRpm = liveState?.telemetry?.actual_rpm ?? 0;
  const cmdRpm = liveState?.telemetry?.commanded_rpm ?? 0;
  const motorStatus = liveState?.telemetry?.motor_status ?? 'NO TELEMETRY';
  const opState = liveState?.operational_state ?? 'NORMAL';
  const affected = (
    liveState?.mechanical_diagnosis?.affected_component ||
    liveState?.sensor_report?.primary_fault?.sensor_type ||
    ''
  ).toLowerCase();
  const stopConf = liveState?.stop_confirmation || {
    stop_command_issued: false,
    physical_stop_confirmed: false,
  };

  const [offset, setOffset] = React.useState(0);
  const [angle, setAngle] = React.useState(0);
  const rpmRef = React.useRef(actualRpm);
  rpmRef.current = actualRpm;

  React.useEffect(() => {
    let rafId = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      const rpm = rpmRef.current;
      if (rpm > 0.5) {
        const pxPerSec = (rpm / 100) * 95;
        const degPerSec = (rpm / 60) * 360;
        setOffset((prev) => (prev + pxPerSec * dt) % 40);
        setAngle((prev) => (prev + degPerSec * dt) % 360);
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, []);

  const motorHighlight =
    hasData &&
    opState !== 'NORMAL' &&
    (affected.includes('motor') || affected.includes('geared') || affected.includes('ds18b20'));
  const rollerHighlight =
    hasData &&
    opState !== 'NORMAL' &&
    (affected.includes('roller') || affected.includes('bearing') || affected.includes('mpu6050') || affected.includes('mpu6500'));
  const beltHighlight =
    hasData &&
    opState !== 'NORMAL' &&
    (affected.includes('belt') || affected.includes('blockage') || affected.includes('friction') || affected.includes('a3144'));

  const sensorHealth = liveState?.telemetry?.sensor_health || {};
  const sensorColor = (name: string) => {
    if (!hasData) return '#94a3b8';
    const aliases: Record<string, string[]> = {
      DS18B20: ['DS18B20', 'DS18B20_1', 'DS18B20_2'],
      MPU6500: ['MPU6500', 'MPU6050'],
      A3144: ['A3144'],
    };
    const keys = aliases[name] || [name];
    const hasFault = keys.some((k) => sensorHealth[k] && sensorHealth[k] !== 'HEALTHY');
    return hasFault ? '#e11d48' : '#10b981';
  };

  const boxPositions = [0, 1, 2].map((i) => {
    const base = (i * 170 + offset * 3.25) % 510;
    return 155 + base;
  });

  const cardSurface = isDark ? '#111113' : '#ffffff';
  const textPrimary = isDark ? '#f4f4f5' : '#18181b';
  const frameFill = isDark ? '#27272a' : '#d8dcf0';
  const legFill = isDark ? '#3f3f46' : '#c7cce4';

  return (
    <div className="bento-card p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-slate-900 dark:text-white">{t('conveyorDigitalTwin')}</h2>
          <p className="text-xs text-slate-500 dark:text-zinc-400">
            {t('digitalTwinSub')}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <span className={stopConf.stop_command_issued ? 'pill-amber' : 'pill-slate'}>
            Stop Signal: {stopConf.stop_command_issued ? 'Sent' : 'None'}
          </span>
          <span
            className={
              !hasData
                ? 'pill-slate'
                : stopConf.verified_physical_stop || stopConf.physical_stop_confirmed
                ? 'pill-green'
                : stopConf.motor_output_disabled && stopConf.zero_measured_rpm
                ? 'pill-amber'
                : 'pill-indigo'
            }
          >
            {!hasData
              ? 'Waiting for Data'
              : stopConf.verified_physical_stop || stopConf.physical_stop_confirmed
              ? 'Verified Stop (0 RPM · Hall OK)'
              : stopConf.motor_output_disabled && stopConf.zero_measured_rpm
              ? 'Output Disabled · 0 Measured (Hall Unverified)'
              : `Belt Moving (${actualRpm.toFixed(1)} RPM)`}
          </span>
        </div>
      </div>

      <svg
        viewBox="0 0 840 205"
        className="w-full h-48 bg-[#F8F9FD] dark:bg-[#050506] border border-slate-200/70 dark:border-zinc-800 rounded-2xl"
      >
        <defs>
          <pattern id="beltCleatsViolet" width="40" height="12" patternUnits="userSpaceOnUse" x={offset}>
            <rect width="40" height="12" fill={isDark ? '#18181b' : '#e5e7f5'} />
            <line x1="0" y1="0" x2="0" y2="12" stroke={isDark ? '#3f3f46' : '#b4b9e6'} strokeWidth="2" />
          </pattern>
        </defs>

        <rect x="145" y="146" width="555" height="6" rx="3" fill={frameFill} />
        <rect x="175" y="152" width="8" height="32" rx="2" fill={legFill} />
        <rect x="655" y="152" width="8" height="32" rx="2" fill={legFill} />

        {boxPositions.map((bx, idx) => (
          <g key={idx} transform={`translate(${bx}, 66)`}>
            <rect
              width="46"
              height="26"
              rx="6"
              fill={cardSurface}
              stroke={beltHighlight ? '#e11d48' : hasData ? '#4F39F6' : '#94a3b8'}
              strokeWidth="2"
            />
            <text x="23" y="17" textAnchor="middle" fill={textPrimary} fontSize="9" fontWeight="700" fontFamily="monospace">
              BOX {idx + 1}
            </text>
          </g>
        ))}

        <rect
          x="145"
          y="94"
          width="555"
          height="12"
          rx="2"
          fill="url(#beltCleatsViolet)"
          stroke={beltHighlight ? '#e11d48' : hasData ? '#4F39F6' : '#94a3b8'}
          strokeWidth={beltHighlight ? '2' : '1.2'}
        />
        <rect
          x="145"
          y="134"
          width="555"
          height="8"
          rx="2"
          fill={frameFill}
          stroke={beltHighlight ? '#e11d48' : isDark ? '#334155' : '#b4b9e6'}
          strokeWidth="1"
        />

        <g transform="translate(145, 118)">
          <circle r="24" fill={cardSurface} stroke={rollerHighlight ? '#e11d48' : hasData ? '#4F39F6' : '#94a3b8'} strokeWidth="2.5" />
          <g transform={`rotate(${angle})`}>
            <line x1="-15" y1="0" x2="15" y2="0" stroke="#94a3b8" strokeWidth="2" />
            <line x1="0" y1="-15" x2="0" y2="15" stroke="#94a3b8" strokeWidth="2" />
          </g>
          <text x="0" y="38" textAnchor="middle" fill="#64748b" fontSize="9" fontWeight="700" fontFamily="monospace">
            DRIVE ROLLER
          </text>
        </g>

        <g transform="translate(700, 118)">
          <circle r="24" fill={cardSurface} stroke={rollerHighlight ? '#e11d48' : '#94a3b8'} strokeWidth="2.5" />
          <g transform={`rotate(${angle})`}>
            <line x1="-15" y1="0" x2="15" y2="0" stroke="#94a3b8" strokeWidth="2" />
            <line x1="0" y1="-15" x2="0" y2="15" stroke="#94a3b8" strokeWidth="2" />
          </g>
          <text x="0" y="38" textAnchor="middle" fill="#64748b" fontSize="9" fontWeight="700" fontFamily="monospace">
            END ROLLER
          </text>
        </g>

        <g transform="translate(24, 90)">
          <rect
            width="92"
            height="56"
            rx="10"
            fill={cardSurface}
            stroke={motorHighlight ? '#e11d48' : motorStatus === 'RUNNING' ? '#10b981' : isDark ? '#334155' : '#cbd5e1'}
            strokeWidth="2"
          />
          <line x1="92" y1="28" x2="121" y2="28" stroke="#94a3b8" strokeWidth="5" />
          <text x="46" y="24" textAnchor="middle" fill={textPrimary} fontSize="10" fontWeight="700">
            12V Motor
          </text>
          <text x="46" y="41" textAnchor="middle" fill={hasData ? '#6366f1' : '#94a3b8'} fontSize="9.5" fontWeight="700" fontFamily="monospace">
            {hasData ? `${actualRpm.toFixed(0)} / ${cmdRpm.toFixed(0)} RPM` : '0 / 0 RPM'}
          </text>
        </g>

        <g transform="translate(24, 28)">
          <rect width="92" height="22" rx="8" fill={cardSurface} stroke={sensorColor('DS18B20')} strokeWidth="1.4" />
          <circle cx="11" cy="11" r="3.5" fill={sensorColor('DS18B20')} />
          <text x="52" y="14" textAnchor="middle" fill={textPrimary} fontSize="9" fontWeight="600" fontFamily="monospace">
            Heat Sensor
          </text>
          <line x1="46" y1="22" x2="46" y2="62" stroke={isDark ? '#334155' : '#cbd5e1'} strokeDasharray="3 3" />
        </g>

        <g transform="translate(152, 22)">
          <rect width="94" height="22" rx="8" fill={cardSurface} stroke={sensorColor('A3144')} strokeWidth="1.4" />
          <circle cx="11" cy="11" r="3.5" fill={sensorColor('A3144')} />
          <text x="53" y="14" textAnchor="middle" fill={textPrimary} fontSize="9" fontWeight="600" fontFamily="monospace">
            Speed Sensor
          </text>
          <line x1="20" y1="22" x2="-6" y2="72" stroke={isDark ? '#334155' : '#cbd5e1'} strokeDasharray="3 3" />
        </g>

        <g transform="translate(544, 166)">
          <rect width="98" height="22" rx="8" fill={cardSurface} stroke={sensorColor('MPU6500')} strokeWidth="1.4" />
          <circle cx="11" cy="11" r="3.5" fill={sensorColor('MPU6500')} />
          <text x="55" y="14" textAnchor="middle" fill={textPrimary} fontSize="9" fontWeight="600" fontFamily="monospace">
            Shake Sensor
          </text>
          <line x1="49" y1="0" x2="49" y2="-20" stroke={isDark ? '#334155' : '#cbd5e1'} strokeDasharray="3 3" />
        </g>

        {hasData && opState === 'CYBERATTACK' && (
          <g transform="translate(295, 14)">
            <rect width="260" height="24" rx="8" fill="#fff1f2" stroke="#e11d48" strokeWidth="1.4" />
            <text x="130" y="16" textAnchor="middle" fill="#be123c" fontSize="9.5" fontWeight="700" fontFamily="monospace">
              SECURITY BLOCKED: {liveState?.security_verdict?.attack_type}
            </text>
          </g>
        )}
      </svg>
    </div>
  );
};

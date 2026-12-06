import React from 'react';
import { Bell, Globe, LogOut, Moon, Search, Settings, ShieldAlert, Sun, Volume2, VolumeX } from 'lucide-react';
import { usePreferences } from '../hooks/usePreferences';
import { LanguageCode } from '../i18n/translations';
import { LiveState, NavTab } from '../types/conveyor';

interface TopStatusBarProps {
  activeTab: NavTab;
  liveState: LiveState | null;
  wsConnected: boolean;
  simActive: boolean;
  username: string;
  onQuickStop: () => void;
  onNavigate: (tab: NavTab) => void;
  onLogout: () => void;
}

export const TopStatusBar: React.FC<TopStatusBarProps> = ({
  liveState,
  wsConnected,
  simActive,
  username,
  onQuickStop,
  onNavigate,
  onLogout,
}) => {
  const { prefs, resolvedTheme, updatePrefs, t } = usePreferences();
  const usbConn = Boolean(liveState?.hardware_connection?.connected);
  const tsMs = liveState?.timestamp ? Date.parse(liveState.timestamp) : NaN;
  const recentHw = Boolean(
    liveState?.source_mode === 'HARDWARE' && !Number.isNaN(tsMs) && Date.now() - tsMs < 35000
  );
  const wifiConn = Boolean(
    liveState?.hardware_connection?.wifi_connected ||
    liveState?.hardware_demo?.wifi_connected ||
    recentHw
  );
  const hwConn = usbConn || wifiConn;
  const ind = liveState?.indicators || {
    green_run: false,
    red_stop: true,
    yellow_alert: false,
    buzzer: false,
  };
  const isSim = simActive || liveState?.source_mode === 'SIMULATION';
  const todayLabel = new Date().toLocaleDateString('en-US', {
    weekday: 'long',
    day: 'numeric',
    month: 'short',
  });

  const toggleTheme = () => {
    updatePrefs({ theme: resolvedTheme === 'dark' ? 'light' : 'dark' });
  };

  return (
    <header className="px-6 pt-5 pb-2 flex flex-wrap items-center justify-between gap-4">
      <div className="flex items-center gap-4 flex-wrap">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-400 dark:text-zinc-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            readOnly
            onClick={() => onNavigate('incidents')}
            placeholder={t('searchPlaceholder')}
            className="w-56 sm:w-64 pl-10 pr-4 py-2 bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 rounded-2xl text-xs text-slate-600 dark:text-zinc-300 placeholder:text-slate-400 dark:placeholder:text-zinc-500 shadow-[0_2px_8px_rgba(15,23,42,0.02)] focus:outline-none cursor-pointer"
          />
        </div>

        <span className="text-xs font-semibold text-[#4F39F6] dark:text-zinc-300">
          {t('today')}, {todayLabel}
        </span>

        {isSim && <span className="pill-amber">{t('simulationMode')}</span>}
      </div>

      <div className="flex items-center gap-2 flex-wrap">
        <div className="hidden md:flex items-center gap-2 px-3.5 py-2 bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 rounded-2xl text-xs text-slate-600 dark:text-zinc-300 shadow-[0_2px_8px_rgba(15,23,42,0.02)]">
          <span className={`w-2 h-2 rounded-full ${hwConn ? 'bg-emerald-500' : 'bg-slate-300 dark:bg-zinc-600'}`} />
          <span className="font-medium text-slate-700 dark:text-zinc-200">
            {usbConn
              ? liveState?.hardware_connection?.port || t('esp32Online')
              : wifiConn
              ? t('esp32Online')
              : t('esp32Offline')}
          </span>
          <span className="text-slate-300 dark:text-zinc-700">·</span>
          <span className={`w-2 h-2 rounded-full ${wsConnected ? 'bg-emerald-500' : 'bg-rose-500'}`} />
          <span className="font-medium text-slate-700 dark:text-zinc-200">
            {wsConnected ? t('wsLive') : t('wsRetry')}
          </span>
        </div>

        {/* Language Quick Switcher */}
        <div className="flex items-center gap-1.5 px-2.5 py-1.5 bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 rounded-2xl shadow-[0_2px_8px_rgba(15,23,42,0.02)]">
          <Globe className="w-3.5 h-3.5 text-slate-400 dark:text-zinc-400" />
          <select
            value={prefs.language}
            onChange={(e) => updatePrefs({ language: e.target.value as LanguageCode })}
            aria-label="Language"
            className="bg-transparent text-xs font-semibold text-slate-700 dark:text-zinc-200 focus:outline-none cursor-pointer"
          >
            <option value="en" className="text-black">EN</option>
            <option value="mr" className="text-black">मराठी</option>
            <option value="hi" className="text-black">हिन्दी</option>
          </select>
        </div>

        <div className="flex items-center gap-2 px-3 py-2 bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 rounded-2xl text-[11px] font-semibold text-slate-600 dark:text-zinc-300 shadow-[0_2px_8px_rgba(15,23,42,0.02)]">
          <span className="flex items-center gap-1" title="Green RUN LED">
            <span className={`w-2 h-2 rounded-full ${ind.green_run ? 'bg-emerald-500' : 'bg-slate-200 dark:bg-zinc-700'}`} />
            RUN
          </span>
          <span className="flex items-center gap-1" title="Red STOP LED">
            <span className={`w-2 h-2 rounded-full ${ind.red_stop ? 'bg-rose-500' : 'bg-slate-200 dark:bg-zinc-700'}`} />
            STOP
          </span>
          <span className="flex items-center gap-1" title="Yellow ALERT LED">
            <span className={`w-2 h-2 rounded-full ${ind.yellow_alert ? 'bg-amber-400' : 'bg-slate-200 dark:bg-zinc-700'}`} />
            ALERT
          </span>
          <span className={`pl-1.5 border-l border-slate-200 dark:border-zinc-700 ${ind.buzzer ? 'text-rose-600' : 'text-slate-400 dark:text-zinc-500'}`}>
            {ind.buzzer ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
          </span>
        </div>

        <button
          onClick={toggleTheme}
          className="w-9 h-9 rounded-2xl bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 hover:bg-slate-50 dark:hover:bg-zinc-900 text-slate-600 dark:text-amber-300 flex items-center justify-center shadow-[0_2px_8px_rgba(15,23,42,0.02)]"
          title={resolvedTheme === 'dark' ? 'Switch to Light Mode' : 'Switch to Black Dark Mode'}
        >
          {resolvedTheme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>

        <button
          onClick={() => onNavigate('settings')}
          className="w-9 h-9 rounded-2xl bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 hover:bg-slate-50 dark:hover:bg-zinc-900 text-slate-600 dark:text-zinc-300 flex items-center justify-center shadow-[0_2px_8px_rgba(15,23,42,0.02)]"
          title={t('settings')}
        >
          <Settings className="w-4 h-4" />
        </button>

        <button
          onClick={() => onNavigate('incidents')}
          className="w-9 h-9 rounded-2xl bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 hover:bg-slate-50 dark:hover:bg-zinc-900 text-slate-600 dark:text-zinc-300 flex items-center justify-center shadow-[0_2px_8px_rgba(15,23,42,0.02)]"
          title={t('incidents')}
        >
          <Bell className="w-4 h-4" />
        </button>

        <button
          onClick={onQuickStop}
          className="px-4 py-2 bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold rounded-full transition-colors inline-flex items-center gap-1.5 shadow-sm"
        >
          <ShieldAlert className="w-3.5 h-3.5" />
          {t('estop')}
        </button>

        <button
          onClick={onLogout}
          title={`Signed in as ${username} — Sign out`}
          className="px-3 py-2 rounded-2xl bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 hover:bg-slate-50 dark:hover:bg-zinc-900 text-slate-600 dark:text-zinc-300 text-xs font-semibold inline-flex items-center gap-1.5 shadow-[0_2px_8px_rgba(15,23,42,0.02)]"
        >
          <LogOut className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">Logout</span>
        </button>
      </div>
    </header>
  );
};

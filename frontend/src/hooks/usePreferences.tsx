import React, { createContext, useContext, useEffect, useState } from 'react';
import { LanguageCode, TRANSLATIONS } from '../i18n/translations';

export type ThemeMode = 'light' | 'dark' | 'system';
export type TempUnit = 'C' | 'F';
export type DensityMode = 'comfortable' | 'compact';

export interface AppPreferences {
  theme: ThemeMode;
  language: LanguageCode;
  density: DensityMode;
  sidebarDefaultExpanded: boolean;
  tempUnit: TempUnit;
  audibleAlerts: boolean;
  toastNotifications: boolean;
  chartBufferSize: number;
}

const DEFAULT_PREFS: AppPreferences = {
  theme: 'light',
  language: 'en',
  density: 'comfortable',
  sidebarDefaultExpanded: false,
  tempUnit: 'C',
  audibleAlerts: true,
  toastNotifications: true,
  chartBufferSize: 180,
};

const STORAGE_KEY = 'conveyorguard_preferences_v1';

interface PreferencesContextValue {
  prefs: AppPreferences;
  resolvedTheme: 'light' | 'dark';
  updatePrefs: (patch: Partial<AppPreferences>) => void;
  resetPrefs: () => void;
  formatTemp: (celsius: number) => string;
  t: (key: string) => string;
}

const PreferencesContext = createContext<PreferencesContextValue | null>(null);

export const PreferencesProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [prefs, setPrefs] = useState<AppPreferences>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) return { ...DEFAULT_PREFS, ...JSON.parse(raw) };
    } catch {
      // ignore
    }
    return DEFAULT_PREFS;
  });

  const [systemDark, setSystemDark] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches
  );

  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const handler = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);

  const resolvedTheme: 'light' | 'dark' =
    prefs.theme === 'system' ? (systemDark ? 'dark' : 'light') : prefs.theme;

  useEffect(() => {
    const root = document.documentElement;
    if (resolvedTheme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
    root.dataset.density = prefs.density;
    root.lang = prefs.language;
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // ignore
    }
  }, [prefs, resolvedTheme]);

  const updatePrefs = (patch: Partial<AppPreferences>) => {
    setPrefs((prev) => ({ ...prev, ...patch }));
  };

  const resetPrefs = () => setPrefs(DEFAULT_PREFS);

  const formatTemp = (celsius: number) => {
    if (prefs.tempUnit === 'F') {
      return `${((celsius * 9) / 5 + 32).toFixed(1)}°F`;
    }
    return `${celsius.toFixed(1)}°C`;
  };

  const t = (key: string): string => {
    return TRANSLATIONS[prefs.language]?.[key] ?? TRANSLATIONS.en[key] ?? key;
  };

  return (
    <PreferencesContext.Provider value={{ prefs, resolvedTheme, updatePrefs, resetPrefs, formatTemp, t }}>
      {children}
    </PreferencesContext.Provider>
  );
};

export function usePreferences() {
  const ctx = useContext(PreferencesContext);
  if (!ctx) throw new Error('usePreferences must be used within PreferencesProvider');
  return ctx;
}

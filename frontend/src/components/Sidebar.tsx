import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Brain,
  ChevronRight,
  Cpu,
  FileText,
  FlaskConical,
  Gauge,
  History,
  Settings,
  ShieldAlert,
  Sliders,
} from 'lucide-react';
import { usePreferences } from '../hooks/usePreferences';
import { NavTab } from '../types/conveyor';

interface SidebarProps {
  activeTab: NavTab;
  onSelect: (tab: NavTab) => void;
  openIncidents: number;
  simActive: boolean;
}

const NAV_ITEMS: { id: NavTab; labelKey: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'overview', labelKey: 'overview', icon: Gauge },
  { id: 'live', labelKey: 'liveTelemetry', icon: Activity },
  { id: 'control', labelKey: 'conveyorControl', icon: Sliders },
  { id: 'sensors', labelKey: 'sensorHealth', icon: Cpu },
  { id: 'mechanical', labelKey: 'mechanical', icon: AlertTriangle },
  { id: 'cybersecurity', labelKey: 'cybersecurity', icon: ShieldAlert },
  { id: 'xai', labelKey: 'xaiAnalysis', icon: Brain },
  { id: 'simulator', labelKey: 'simulator', icon: FlaskConical },
  { id: 'incidents', labelKey: 'incidents', icon: History },
  { id: 'reports', labelKey: 'reports', icon: FileText },
  { id: 'settings', labelKey: 'settings', icon: Settings },
];

export const Sidebar: React.FC<SidebarProps> = ({
  activeTab,
  onSelect,
  openIncidents,
  simActive,
}) => {
  const { prefs, t } = usePreferences();
  const [expanded, setExpanded] = useState(prefs.sidebarDefaultExpanded);

  useEffect(() => {
    setExpanded(prefs.sidebarDefaultExpanded);
  }, [prefs.sidebarDefaultExpanded]);

  return (
    <aside
      className={`${
        expanded ? 'w-60' : 'w-[76px]'
      } shrink-0 sticky top-0 h-screen bg-white dark:bg-[#0A0A0B] border-r border-slate-200/70 dark:border-zinc-800 flex flex-col items-center py-4 select-none transition-all duration-200 z-20`}
    >
      <div className="w-full px-3.5 flex items-center justify-between mb-4 shrink-0">
        <button
          onClick={() => onSelect('overview')}
          className="flex items-center gap-2.5"
          title={t('appName')}
        >
          <div className="w-9 h-9 rounded-full bg-gradient-to-br from-[#26272B] to-[#4F39F6] text-white flex items-center justify-center shadow-sm shrink-0">
            <svg viewBox="0 0 24 24" className="w-4.5 h-4.5" fill="none" stroke="currentColor" strokeWidth="2.2">
              <circle cx="12" cy="12" r="8" />
              <path d="M7 9c3-2 7 2 10 0M7 12c3-2 7 2 10 0M7 15c3-2 7 2 10 0" />
            </svg>
          </div>
          {expanded && (
            <span className="text-sm font-bold text-slate-900 dark:text-white tracking-tight whitespace-nowrap">
              {t('appName')}
            </span>
          )}
        </button>

        <button
          onClick={() => setExpanded(!expanded)}
          className="w-6 h-6 rounded-full hover:bg-slate-100 dark:hover:bg-zinc-800 text-slate-400 flex items-center justify-center transition-transform"
          title={expanded ? 'Collapse sidebar' : 'Expand sidebar'}
        >
          <ChevronRight className={`w-3.5 h-3.5 transition-transform ${expanded ? 'rotate-180' : ''}`} />
        </button>
      </div>

      <nav className="flex-1 w-full px-2.5 space-y-1 flex flex-col items-center justify-between overflow-y-auto py-1">
        <div className="w-full space-y-1 flex flex-col items-center">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            const label = t(item.labelKey);
            const isSettings = item.id === 'settings';
            return (
              <React.Fragment key={item.id}>
                {isSettings && (
                  <div className="w-full my-1 border-t border-slate-100 dark:border-zinc-800/90" />
                )}
                <button
                  onClick={() => onSelect(item.id)}
                  title={label}
                  className={`relative ${
                    expanded ? 'w-full justify-between px-3' : 'w-10 justify-center'
                  } h-10 rounded-xl flex items-center transition-all shrink-0 ${
                    isActive
                      ? 'bg-[#26272B] dark:bg-white text-white dark:text-black shadow-sm'
                      : 'text-slate-400 dark:text-zinc-500 hover:bg-slate-100 dark:hover:bg-zinc-900 hover:text-slate-800 dark:hover:text-white'
                  }`}
                >
                  <span className="flex items-center gap-3">
                    <Icon className="w-[17px] h-[17px] shrink-0" />
                    {expanded && (
                      <span className="text-xs font-semibold whitespace-nowrap">{label}</span>
                    )}
                  </span>

                  {item.id === 'incidents' && openIncidents > 0 && (
                    <span
                      className={`${
                        expanded ? '' : 'absolute -top-1 -right-1'
                      } min-w-[17px] h-[17px] px-1 text-[10px] font-bold bg-rose-500 text-white rounded-full flex items-center justify-center`}
                    >
                      {openIncidents}
                    </span>
                  )}

                  {item.id === 'simulator' && simActive && !expanded && (
                    <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-amber-400" />
                  )}
                </button>
              </React.Fragment>
            );
          })}
        </div>
      </nav>
    </aside>
  );
};

import React, { useEffect, useState } from 'react';
import { AlertCircle, Eye, EyeOff, Lock, Moon, ShieldCheck, Sun, User } from 'lucide-react';
import { usePreferences } from '../hooks/usePreferences';
import { api } from '../services/api';

interface LoginPageProps {
  onLoginSuccess: (token: string, username: string) => void;
}

export const LoginPage: React.FC<LoginPageProps> = ({ onLoginSuccess }) => {
  const { resolvedTheme, updatePrefs } = usePreferences();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [slowNotice, setSlowNotice] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!loading) {
      setSlowNotice(false);
      return;
    }
    const id = window.setTimeout(() => setSlowNotice(true), 3000);
    return () => clearTimeout(id);
  }, [loading]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!username.trim() || !password) {
      setError('Please enter both username and password.');
      return;
    }
    setLoading(true);
    try {
      const res = await api.login(username.trim(), password);
      onLoginSuccess(res.token, res.username);
    } catch (err: any) {
      setError(err?.message || 'Sign in failed. Please check your credentials.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#F5F6FA] dark:bg-black text-[#18181B] dark:text-zinc-100 flex flex-col justify-center items-center px-4 py-10 relative">
      <button
        type="button"
        onClick={() => updatePrefs({ theme: resolvedTheme === 'dark' ? 'light' : 'dark' })}
        className="absolute top-6 right-6 w-10 h-10 rounded-2xl bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 hover:bg-slate-50 dark:hover:bg-zinc-900 text-slate-600 dark:text-amber-300 flex items-center justify-center shadow-sm"
        title={resolvedTheme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode'}
      >
        {resolvedTheme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
      </button>

      <div className="w-full max-w-md bg-white dark:bg-[#111113] border border-slate-200/80 dark:border-zinc-800 rounded-3xl shadow-[0_20px_60px_rgba(15,23,42,0.08)] dark:shadow-[0_20px_60px_rgba(0,0,0,0.6)] p-8">
        <div className="flex flex-col items-center text-center mb-7">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-br from-[#26272B] to-[#4F39F6] text-white flex items-center justify-center shadow-md mb-4">
            <svg viewBox="0 0 24 24" className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth="2.2">
              <circle cx="12" cy="12" r="8" />
              <path d="M7 9c3-2 7 2 10 0M7 12c3-2 7 2 10 0M7 15c3-2 7 2 10 0" />
            </svg>
          </div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900 dark:text-white">
            ConveyorGuard AI
          </h1>
          <p className="text-xs text-slate-500 dark:text-zinc-400 mt-1.5">
            Sign in to access industrial telemetry, motor control &amp; diagnostics
          </p>
        </div>

        {error && (
          <div className="mb-5 px-3.5 py-2.5 rounded-2xl bg-rose-50 dark:bg-rose-500/10 border border-rose-200 dark:border-rose-500/30 text-rose-700 dark:text-rose-300 text-xs flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-zinc-300 mb-1.5">
              Operator Username
            </label>
            <div className="relative">
              <User className="w-4 h-4 text-slate-400 dark:text-zinc-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="Enter username"
                disabled={loading}
                className="w-full pl-10 pr-4 py-2.5 rounded-2xl bg-slate-50 dark:bg-zinc-900/80 border border-slate-200 dark:border-zinc-800 text-sm text-slate-900 dark:text-white placeholder:text-slate-400 dark:placeholder:text-zinc-500 focus:outline-none focus:ring-2 focus:ring-[#4F39F6]/40 focus:border-[#4F39F6]"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-zinc-300 mb-1.5">
              Password
            </label>
            <div className="relative">
              <Lock className="w-4 h-4 text-slate-400 dark:text-zinc-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password"
                disabled={loading}
                className="w-full pl-10 pr-10 py-2.5 rounded-2xl bg-slate-50 dark:bg-zinc-900/80 border border-slate-200 dark:border-zinc-800 text-sm text-slate-900 dark:text-white placeholder:text-slate-400 dark:placeholder:text-zinc-500 focus:outline-none focus:ring-2 focus:ring-[#4F39F6]/40 focus:border-[#4F39F6]"
              />
              <button
                type="button"
                onClick={() => setShowPassword(!showPassword)}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-zinc-200"
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 px-4 rounded-2xl bg-[#4F39F6] hover:bg-[#4330D8] disabled:opacity-60 text-white text-sm font-semibold transition-colors shadow-sm flex items-center justify-center gap-2 mt-2"
          >
            <ShieldCheck className="w-4 h-4" />
            {loading ? 'Signing in...' : 'Sign In'}
          </button>

          {slowNotice && (
            <p className="text-[11px] text-center text-slate-500 dark:text-zinc-400">
              Waking backend server—first request can take ~30 seconds…
            </p>
          )}
        </form>

        <div className="mt-6 pt-5 border-t border-slate-100 dark:border-zinc-800/80 text-center">
          <p className="text-[11px] text-slate-400 dark:text-zinc-500">
            Protected SCADA / SOC Console · Authorized Operators Only
          </p>
        </div>
      </div>
    </div>
  );
};

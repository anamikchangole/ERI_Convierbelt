import React, { useState } from 'react';
import { ChevronDown, HelpCircle } from 'lucide-react';

interface SectionGuideProps {
  title: string;
  useText: string;
  workingText: string;
  defaultOpen?: boolean;
}

export const SectionGuide: React.FC<SectionGuideProps> = ({
  title,
  useText,
  workingText,
  defaultOpen = true,
}) => {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <div className="rounded-2xl bg-indigo-50/75 dark:bg-zinc-900 border border-indigo-200/70 dark:border-zinc-800 px-4 py-3 text-xs">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="w-full flex items-center justify-between gap-2 text-left"
      >
        <span className="inline-flex items-center gap-2 font-semibold text-[#4F39F6] dark:text-indigo-400">
          <HelpCircle className="w-4 h-4 shrink-0" />
          <span>{title} — What is this page &amp; how does it work?</span>
        </span>
        <ChevronDown
          className={`w-4 h-4 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open && (
        <div className="mt-2.5 pt-2.5 border-t border-indigo-200/50 dark:border-zinc-800 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs leading-relaxed">
          <div>
            <span className="font-bold text-slate-900 dark:text-white">What it is for: </span>
            <span className="text-slate-700 dark:text-zinc-300">{useText}</span>
          </div>
          <div>
            <span className="font-bold text-slate-900 dark:text-white">How it works: </span>
            <span className="text-slate-700 dark:text-zinc-300">{workingText}</span>
          </div>
        </div>
      )}
    </div>
  );
};

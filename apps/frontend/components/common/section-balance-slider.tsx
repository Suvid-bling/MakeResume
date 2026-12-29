'use client';

import { useId } from 'react';
import { useTranslations } from '@/lib/i18n';
import { MAX_WORK_SHARE, MIN_WORK_SHARE, WORK_SHARE_STEP } from '@/lib/utils/section-balance';

interface SectionBalanceSliderProps {
  /** Work experience's percentage; projects get the rest. */
  value: number;
  onChange: (value: number) => void;
  description?: string;
  disabled?: boolean;
}

export function SectionBalanceSlider({
  value,
  onChange,
  description,
  disabled = false,
}: SectionBalanceSliderProps) {
  const { t } = useTranslations();
  const inputId = useId();
  const descriptionId = useId();
  const work = t('sectionBalance.work', { percent: value });
  const projects = t('sectionBalance.projects', { percent: 100 - value });

  return (
    <div className="space-y-2 border border-ink bg-white p-4 shadow-sw-nested">
      <label
        htmlFor={inputId}
        className="block font-mono text-sm font-bold uppercase tracking-wider text-ink"
      >
        {t('sectionBalance.label')}
      </label>
      <input
        id={inputId}
        type="range"
        min={MIN_WORK_SHARE}
        max={MAX_WORK_SHARE}
        step={WORK_SHARE_STEP}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        disabled={disabled}
        aria-valuetext={`${work}, ${projects}`}
        aria-describedby={description ? descriptionId : undefined}
        className="w-full accent-ink disabled:cursor-not-allowed disabled:opacity-50"
      />
      <div className="flex justify-between gap-4 font-mono text-xs tabular-nums text-ink">
        <span>{work}</span>
        <span className="text-right">{projects}</span>
      </div>
      {description && (
        <p id={descriptionId} className="font-sans text-xs text-steel">
          {description}
        </p>
      )}
    </div>
  );
}

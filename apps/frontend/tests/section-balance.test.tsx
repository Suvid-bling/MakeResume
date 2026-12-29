import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SectionBalanceSlider } from '@/components/common/section-balance-slider';
import {
  BALANCE_ENABLED_STORAGE_KEY,
  WORK_SHARE_STORAGE_KEY,
  buildSectionBalanceOption,
  readBalanceEnabled,
  readWorkShare,
  writeBalanceEnabled,
  writeWorkShare,
} from '@/lib/utils/section-balance';

vi.mock('@/lib/i18n', () => ({
  useTranslations: () => ({
    t: (key: string, params?: { percent?: number }) =>
      params?.percent === undefined ? key : `${key}:${params.percent}`,
  }),
}));

describe('section balance settings', () => {
  beforeEach(() => localStorage.clear());

  it('defaults to 60 and off', () => {
    expect(readWorkShare()).toBe(60);
    expect(readBalanceEnabled()).toBe(false);
  });

  it('remembers the saved share and switch', () => {
    writeWorkShare(30);
    writeBalanceEnabled(true);
    expect(readWorkShare()).toBe(30);
    expect(readBalanceEnabled()).toBe(true);
    expect(localStorage.getItem(WORK_SHARE_STORAGE_KEY)).toBe('30');
    expect(localStorage.getItem(BALANCE_ENABLED_STORAGE_KEY)).toBe('true');
  });

  it.each(['0', '5', '45', '100', 'abc'])('ignores the saved value %s', (saved) => {
    localStorage.setItem(WORK_SHARE_STORAGE_KEY, saved);
    expect(readWorkShare()).toBe(60);
  });

  it('sends the share only when switched on and the mode rewrites rows', () => {
    expect(buildSectionBalanceOption(true, 40, 'keywords')).toEqual({ workShare: 40 });
    expect(buildSectionBalanceOption(true, 40, 'create')).toEqual({ workShare: 40 });
    expect(buildSectionBalanceOption(false, 40, 'keywords')).toEqual({});
    expect(buildSectionBalanceOption(true, 40, 'nudge')).toEqual({});
  });
});

describe('SectionBalanceSlider', () => {
  it('runs from 10 to 90 in tens and shows both shares', () => {
    const onChange = vi.fn();
    render(<SectionBalanceSlider value={40} onChange={onChange} />);
    const slider = screen.getByRole('slider', { name: 'sectionBalance.label' });

    expect(slider).toHaveAttribute('min', '10');
    expect(slider).toHaveAttribute('max', '90');
    expect(slider).toHaveAttribute('step', '10');
    expect(screen.getByText('sectionBalance.work:40')).toBeInTheDocument();
    expect(screen.getByText('sectionBalance.projects:60')).toBeInTheDocument();

    fireEvent.change(slider, { target: { value: '70' } });
    expect(onChange).toHaveBeenCalledWith(70);
  });
});

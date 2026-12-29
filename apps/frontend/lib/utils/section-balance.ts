import { safeStorage } from '@/lib/utils/resume-draft-storage';

/** Work experience's percentage of the work and project text; projects get the rest. */
export const MIN_WORK_SHARE = 10;
export const MAX_WORK_SHARE = 90;
export const WORK_SHARE_STEP = 10;
export const DEFAULT_WORK_SHARE = 60;

export const WORK_SHARE_STORAGE_KEY = 'section_balance_work_share';
export const BALANCE_ENABLED_STORAGE_KEY = 'tailor_section_balance';

function isWorkShare(value: number): boolean {
  return value >= MIN_WORK_SHARE && value <= MAX_WORK_SHARE && value % WORK_SHARE_STEP === 0;
}

/** Saved share, shared by Tailor and the resume wizard. */
export function readWorkShare(): number {
  const saved = Number(safeStorage.get(WORK_SHARE_STORAGE_KEY));
  return isWorkShare(saved) ? saved : DEFAULT_WORK_SHARE;
}

export function writeWorkShare(share: number): void {
  safeStorage.set(WORK_SHARE_STORAGE_KEY, String(share));
}

/** Whether Tailor sends the balance; off unless saved on. */
export function readBalanceEnabled(): boolean {
  return safeStorage.get(BALANCE_ENABLED_STORAGE_KEY) === 'true';
}

export function writeBalanceEnabled(enabled: boolean): void {
  safeStorage.set(BALANCE_ENABLED_STORAGE_KEY, enabled ? 'true' : 'false');
}

/** Light nudge never rewrites rows, so the balance does nothing there. */
export function isSectionBalanceAvailable(promptId: string | null | undefined): boolean {
  return promptId !== 'nudge';
}

/** Preview request option for the balance; nothing is sent when it is off or unavailable. */
export function buildSectionBalanceOption(
  enabled: boolean,
  workShare: number,
  promptId: string | null | undefined
): { workShare?: number } {
  return enabled && isSectionBalanceAvailable(promptId) ? { workShare } : {};
}

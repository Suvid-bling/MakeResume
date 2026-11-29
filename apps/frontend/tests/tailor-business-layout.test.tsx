import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TailorPage from '@/app/(default)/tailor/page';
import { TailorProgress } from '@/components/tailor/tailor-progress';
import {
  BUSINESS_LAYOUT_STORAGE_KEY,
  buildBusinessLayoutOption,
  isBusinessLayoutAvailable,
  readBusinessLayout,
  writeBusinessLayout,
} from '@/lib/utils/tailor-length-settings';

const api = vi.hoisted(() => ({
  upload: vi.fn(),
  preview: vi.fn(),
  list: vi.fn(),
  promptOptions: [] as { id: string }[],
  defaultPrompt: 'keywords',
}));
const t = (key: string) => key;
const router = { push: vi.fn(), back: vi.fn() };
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/lib/i18n', () => ({ useTranslations: () => ({ t, locale: 'en' }) }));
vi.mock('@/lib/api/resume', () => ({
  uploadJobDescriptions: api.upload,
  previewImproveResume: api.preview,
  confirmImproveResume: vi.fn(),
  fetchResumeList: api.list,
  toPageFitSettings: () => ({}),
}));
vi.mock('@/lib/api/config', () => ({
  fetchPromptConfig: async () => ({
    prompt_options: api.promptOptions,
    default_prompt_id: api.defaultPrompt,
  }),
}));
vi.mock('@/components/common/resume_previewer_context', () => ({
  useResumePreview: () => ({ setImprovedData: vi.fn() }),
}));
vi.mock('@/lib/context/status-cache', () => ({
  useStatusCache: () => ({
    status: { llm_configured: true },
    isLoading: false,
    incrementJobs: vi.fn(),
    incrementImprovements: vi.fn(),
    incrementResumes: vi.fn(),
  }),
}));

const JOB = 'A software engineer role building useful tools with Python and SQL.';

describe('business layout settings', () => {
  beforeEach(() => localStorage.clear());

  it('is off unless saved on, and reads back what was written', () => {
    expect(readBusinessLayout()).toBe(false);
    writeBusinessLayout(true);
    expect(localStorage.getItem(BUSINESS_LAYOUT_STORAGE_KEY)).toBe('true');
    expect(readBusinessLayout()).toBe(true);
    writeBusinessLayout(false);
    expect(readBusinessLayout()).toBe(false);
  });

  it('treats a stray stored value as off', () => {
    localStorage.setItem(BUSINESS_LAYOUT_STORAGE_KEY, 'yes');
    expect(readBusinessLayout()).toBe(false);
  });

  it('is unavailable only for Light nudge', () => {
    expect(isBusinessLayoutAvailable('nudge')).toBe(false);
    for (const id of ['keywords', 'full', 'heavy', 'create', null, undefined]) {
      expect(isBusinessLayoutAvailable(id)).toBe(true);
    }
  });

  it('sends the option only when it is on and the mode rewrites rows', () => {
    expect(buildBusinessLayoutOption(true, 'full')).toEqual({ businessLayout: true });
    expect(buildBusinessLayoutOption(true, 'create')).toEqual({ businessLayout: true });
    expect(buildBusinessLayoutOption(false, 'full')).toEqual({});
    expect(buildBusinessLayoutOption(true, 'nudge')).toEqual({});
  });
});

describe('previewImproveResume request body', () => {
  afterEach(() => vi.unstubAllGlobals());

  async function bodyFor(options?: { businessLayout?: boolean }) {
    const actual = await vi.importActual<typeof import('@/lib/api/resume')>('@/lib/api/resume');
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ request_id: 'x', data: {} }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    );
    vi.stubGlobal('fetch', fetchMock);
    await actual.previewImproveResume('r1', 'j1', 'full', options);
    return JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string);
  }

  it('carries business_layout when the option is given', async () => {
    expect(await bodyFor({ businessLayout: true })).toMatchObject({ business_layout: true });
  });

  it('leaves the body as it was when the option is not given', async () => {
    const body = await bodyFor();
    expect(body).not.toHaveProperty('business_layout');
    expect(body).toEqual({ resume_id: 'r1', job_id: 'j1', prompt_id: 'full' });
  });
});

describe('tailor page switch', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    localStorage.clear();
    localStorage.setItem('master_resume_id', 'master');
    api.promptOptions = [];
    api.defaultPrompt = 'keywords';
    api.list.mockResolvedValue([
      {
        resume_id: 'master',
        is_master: true,
        is_default_master: true,
        processing_status: 'ready',
        title: 'M',
        filename: null,
        parent_id: null,
        created_at: '',
        updated_at: '',
      },
    ]);
    api.upload.mockResolvedValue('job');
    api.preview.mockReturnValue(new Promise(() => {}));
  });

  const switchControl = () =>
    screen.getByRole('switch', { name: /tailor\.length\.businessLayoutLabel/ });

  async function renderPage() {
    render(<TailorPage />);
    await act(async () => {});
  }

  async function generate() {
    fireEvent.change(screen.getByRole('textbox'), { target: { value: JOB } });
    await act(async () => screen.getByRole('button', { name: 'tailor.generateTailored' }).click());
  }

  it('starts off, and a preview then carries no business layout option', async () => {
    await renderPage();
    expect(switchControl()).toHaveAttribute('aria-checked', 'false');
    expect(switchControl()).toBeEnabled();
    await generate();
    expect(api.preview).toHaveBeenCalledTimes(1);
    expect(api.preview.mock.calls[0][3]).not.toHaveProperty('businessLayout');
  });

  it('turning it on is saved and sent with the preview request', async () => {
    await renderPage();
    fireEvent.click(switchControl());
    expect(switchControl()).toHaveAttribute('aria-checked', 'true');
    expect(localStorage.getItem(BUSINESS_LAYOUT_STORAGE_KEY)).toBe('true');
    await generate();
    expect(api.preview.mock.calls[0][3]).toMatchObject({ businessLayout: true });
  });

  it('restores the saved choice on the next visit', async () => {
    writeBusinessLayout(true);
    await renderPage();
    expect(switchControl()).toHaveAttribute('aria-checked', 'true');
    await generate();
    expect(api.preview.mock.calls[0][3]).toMatchObject({ businessLayout: true });
  });

  it('is greyed out, off and unsent for Light nudge, and keeps the saved choice', async () => {
    writeBusinessLayout(true);
    api.defaultPrompt = 'nudge';
    await renderPage();
    expect(switchControl()).toBeDisabled();
    expect(switchControl()).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByText('tailor.length.businessLayoutNudge')).toBeInTheDocument();
    await generate();
    expect(api.preview.mock.calls[0][3]).not.toHaveProperty('businessLayout');
    // The saved choice is not lost; it applies again in a mode that rewrites rows.
    expect(localStorage.getItem(BUSINESS_LAYOUT_STORAGE_KEY)).toBe('true');
  });

  it('explains the switch while it is available', async () => {
    await renderPage();
    expect(screen.getByText('tailor.length.businessLayoutDescription')).toBeInTheDocument();
    expect(screen.queryByText('tailor.length.businessLayoutNudge')).toBeNull();
  });
});

describe('TailorProgress with business paragraphs', () => {
  beforeEach(() => vi.resetAllMocks());

  const names = () => screen.getAllByRole('listitem').map((row) => row.textContent ?? '');

  it('shows the writing critique and rewrite steps by default', () => {
    render(<TailorProgress stage={null} elapsed={0} withSelection={false} withRewrite />);
    expect(names().join('|')).toContain('tailor.progress.steps.critique');
    expect(names().join('|')).toContain('tailor.progress.steps.rewrite');
  });

  it('drops both steps when the writing pass is code only', () => {
    render(
      <TailorProgress
        stage={null}
        elapsed={0}
        withSelection={false}
        withRewrite={false}
        withCritique={false}
      />
    );
    expect(names().join('|')).not.toContain('tailor.progress.steps.critique');
    expect(names().join('|')).not.toContain('tailor.progress.steps.rewrite');
    expect(names().join('|')).toContain('tailor.progress.steps.verify');
  });
});

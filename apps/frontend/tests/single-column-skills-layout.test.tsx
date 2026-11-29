import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import Resume, { type ResumeData } from '@/components/dashboard/resume-component';

vi.mock('@/lib/i18n', () => ({ useTranslations: () => ({ t: (k: string) => k }) }));

/**
 * Single-column templates (swiss-single, modern): Skills & Awards rows start at the
 * section's left edge, and skill rows carry no "Technical Skills" heading of their own.
 */
const data = {
  personalInfo: { name: 'Ana Souza' },
  additional: {
    technicalSkills: ['Delivery: Python, API design', 'Evaluation: eval sets, accuracy'],
    certificationsTraining: ['AWS Solutions Architect'],
    awards: ['Hackathon winner'],
  },
} as ResumeData;

describe.each(['swiss-single', 'modern'] as const)('%s skills & awards', (template) => {
  it('shows no "Technical Skills" heading, only the group labels', () => {
    const { container } = render(
      <Resume
        resumeData={data}
        template={template}
        additionalSectionLabels={{ technicalSkills: 'Technical Skills:' }}
      />
    );
    expect(container.textContent).not.toContain('Technical Skills:');
    expect(container.textContent).toMatch(/Delivery:\s*Python/);
    expect(container.textContent).toMatch(/Evaluation:\s*eval sets/);
  });

  it('has no label column, so every row lines up with the content above', () => {
    const { container } = render(<Resume resumeData={data} template={template} />);
    const section = Array.from(container.querySelectorAll('[data-resume-section]')).find((el) =>
      el.textContent?.includes('Delivery:')
    );
    expect(section).toBeDefined();
    expect(section?.querySelector('.w-32')).toBeNull();
  });

  it('prints at most three rows, counting skills, certifications and awards together', () => {
    const many = {
      ...data,
      additional: {
        technicalSkills: ['A: a1, a2', 'B: b1', 'C: c1', 'D: d1'],
        certificationsTraining: ['Cert X'],
        awards: ['Award Y'],
      },
    } as ResumeData;
    const { container } = render(<Resume resumeData={many} template={template} />);
    const section = Array.from(container.querySelectorAll('[data-resume-section]')).find((el) =>
      el.textContent?.includes('A:')
    );
    expect(section?.querySelectorAll('[data-resume-item]')).toHaveLength(3);
    expect(container.textContent).toMatch(/A:\s*a1/);
    expect(container.textContent).toMatch(/C:\s*c1/);
    for (const hidden of ['D:', 'd1', 'Cert X', 'Award Y']) {
      expect(container.textContent).not.toContain(hidden);
    }
  });

  it('fills the three rows from certifications and awards when skills are short', () => {
    const { container } = render(<Resume resumeData={data} template={template} />);
    // Two skill groups plus certifications fill the three rows; awards is the fourth.
    expect(container.textContent).toContain('AWS Solutions Architect');
    expect(container.textContent).not.toContain('Hackathon winner');
  });

  it('keeps the certification and award labels inline in front of their items', () => {
    const threeRows = {
      ...data,
      additional: { ...data.additional, technicalSkills: ['Delivery: Python'] },
    } as ResumeData;
    const { container } = render(<Resume resumeData={threeRows} template={template} />);
    expect(container.textContent).toMatch(/Certifications:\s*AWS Solutions Architect/);
    expect(container.textContent).toMatch(/Awards:\s*Hackathon winner/);
  });
});

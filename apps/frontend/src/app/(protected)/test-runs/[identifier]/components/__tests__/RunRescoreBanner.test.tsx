import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import RunRescoreBanner from '../RunRescoreBanner';
import RunNameCell from '../../../components/RunNameCell';
import { rescoreOf } from '@/utils/run-rescore';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

const RESCORE = {
  id: 'run-2',
  name: 'mystic-cockroach',
  run_config: { rescore: { source_run_id: 'run-0' } },
  rescore_source: { id: 'run-0', name: 'confident-donkey' },
} as unknown as TestRunDetail;

describe('RunRescoreBanner', () => {
  it('says which run the re-score judged again and links it', async () => {
    const { container } = render(<RunRescoreBanner testRun={RESCORE} />);

    expect(
      screen.getByText('Re-score of confident-donkey')
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View run' })).toHaveAttribute(
      'href',
      '/test-runs/run-0'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('has no link for production traces', () => {
    render(
      <RunRescoreBanner
        testRun={
          {
            id: 'run-3',
            run_config: { rescore: { window: { environment: 'production' } } },
          } as unknown as TestRunDetail
        }
      />
    );

    expect(
      screen.getByText('Re-score of production traces, in production')
    ).toBeInTheDocument();
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('shows nothing on a run that called its endpoint', () => {
    const { container } = render(
      <RunRescoreBanner testRun={{ id: 'run-1' } as unknown as TestRunDetail} />
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe('RunNameCell re-score mark', () => {
  it('links the re-scored run from the list', async () => {
    const { container } = render(
      <RunNameCell
        name="mystic-cockroach"
        schedule={null}
        rescore={rescoreOf(RESCORE)}
      />
    );

    expect(
      screen.getByRole('link', { name: 'Re-score of confident-donkey' })
    ).toHaveAttribute('href', '/test-runs/run-0');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('names a production re-score without a link', async () => {
    const { container } = render(
      <RunNameCell
        name="dignified-anemone"
        schedule={null}
        rescore={{
          label: 'Re-score of production traces',
          what: 'production traces',
          href: null,
        }}
      />
    );

    expect(
      screen.getByRole('img', { name: 'Re-score of production traces' })
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });
});

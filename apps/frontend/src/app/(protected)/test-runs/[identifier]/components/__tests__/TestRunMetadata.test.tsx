import { render, screen } from '@/test-utils';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { TestRunMetadata } from '../TestRunDetailHeader';

const run = (fields: Partial<TestRunDetail>) =>
  ({
    id: 'r-1',
    created_at: '2026-01-01T00:00:00Z',
    ...fields,
  }) as TestRunDetail;

describe('TestRunMetadata', () => {
  it('names the branch of a development run', () => {
    render(
      <TestRunMetadata
        testRun={run({
          origin: 'local',
          dev_work: { branch: 'feat/refunds' },
        })}
      />
    );
    expect(
      screen.getByText('Development run on branch feat/refunds')
    ).toBeVisible();
  });

  it('says nothing about where any other run came from', () => {
    render(<TestRunMetadata testRun={run({ origin: 'platform' })} />);
    expect(screen.queryByText(/Development run/)).not.toBeInTheDocument();
  });
});

import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import RunNameCell, { developmentOf } from '../RunNameCell';

const run = (fields: Partial<TestRunDetail>) => fields as TestRunDetail;

describe('RunNameCell', () => {
  it('marks a development run and names its branch, on focus too', async () => {
    render(
      <RunNameCell
        name="brave-otter"
        schedule={null}
        development={developmentOf(
          run({ origin: 'local', dev_work: { branch: 'feat/refunds' } })
        )}
      />
    );
    expect(screen.getByText('brave-otter')).toBeVisible();
    expect(screen.getByText('Dev')).toBeVisible();
    await userEvent.tab();
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      'Development run on branch feat/refunds'
    );
  });

  it('marks no regular run', () => {
    const dev_work = { branch: 'main' };
    expect(developmentOf(run({ origin: 'platform' }))).toBeNull();
    expect(developmentOf(run({ origin: 'cli', dev_work }))).toBeNull();
    expect(developmentOf(run({ origin: 'local', dev_work: null }))).toBe(
      'Development run'
    );
  });
});

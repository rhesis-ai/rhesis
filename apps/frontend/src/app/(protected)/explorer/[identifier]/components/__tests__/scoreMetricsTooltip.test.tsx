import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import type { ExplorerMetricEvalDetail } from '@/utils/api-client/interfaces/explorer';
import { UnlabelledChip } from '../scoreMetricsTooltip';

const skipped = { score: 0, not_applicable: true, reason: 'No context.' };
const undecided = { score: 0.4, reason: 'No threshold.' };

describe('UnlabelledChip', () => {
  it.each([
    [undefined, 'N/A'],
    [{ skipped }, 'Not applicable'],
    [{ skipped, undecided }, 'Inconclusive'],
  ])('with metrics %j reads %s', (metrics, label) => {
    render(
      <UnlabelledChip
        metrics={metrics as unknown as Record<string, ExplorerMetricEvalDetail>}
      />
    );

    expect(screen.getByText(label)).toBeInTheDocument();
  });
});

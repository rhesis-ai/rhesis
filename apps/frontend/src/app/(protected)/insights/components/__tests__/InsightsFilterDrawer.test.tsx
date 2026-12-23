import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: { session_token: 't' }, status: 'authenticated' }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ getTestRuns: jest.fn().mockResolvedValue([]) }),
  })),
}));

import InsightsFilterDrawer from '../InsightsFilterDrawer';

function renderDrawer(props: Record<string, unknown> = {}) {
  const defaults = {
    open: true,
    onClose: jest.fn(),
    filters: DEFAULT_INSIGHTS_FILTERS,
    // The source section does not read endpoints, so none are needed here.
    projectEndpoints: [],
    endpointsLoading: false,
    requirementOptions: [],
    onApply: jest.fn(),
  };
  return render(<InsightsFilterDrawer {...defaults} {...props} />);
}

describe('InsightsFilterDrawer span source', () => {
  it('offers the source only on the span tab', () => {
    renderDrawer({ scope: 'requirements' });
    expect(screen.queryByText('Results from')).not.toBeInTheDocument();
  });

  it('resets the source back to counting both', async () => {
    const user = userEvent.setup();
    const onSpanSourceChange = jest.fn();
    renderDrawer({
      scope: 'spans',
      spanSource: 'production',
      onSpanSourceChange,
    });

    expect(screen.getByText('Results from')).toBeInTheDocument();
    // Reset drops the drawer's draft; Apply commits it, as for every filter here.
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onSpanSourceChange).toHaveBeenCalledWith('both');
  });
});

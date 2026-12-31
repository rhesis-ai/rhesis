import * as React from 'react';
import userEvent from '@testing-library/user-event';
import { render, screen } from '@/test-utils';
import InsightsPage from '../InsightsPage';
import { useRequirementInsightsData } from '../../hooks/useRequirementInsightsData';
import { fetchNewestInsightsRunIds } from '../../utils/requirement-insights-utils';

// The hooks return the same lists on every render, as the real ones do.
const mockEndpoints = [{ id: 'ep-1', name: 'Refund agent', project_id: 'p-1' }];
const NO_RESULTS = { summary: null, columns: [], requirementOptions: [] };

jest.mock('@/hooks/useDetailTabNav', () => ({
  useDetailTabNav: () => {
    const [activeTab, handleTabChange] = jest
      .requireActual<typeof React>('react')
      .useState(0);
    return { activeTab, handleTabChange };
  },
}));
jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'p-1' } }),
}));
jest.mock('@/contexts/OnboardingContext', () => ({
  useOnboarding: () => ({ progress: {}, markStepComplete: jest.fn() }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/hooks/useIsAuthenticated', () => ({
  useUserScope: () => 'user-1',
  useIsAuthenticated: () => false,
}));
jest.mock('@/hooks/usePageAuthGate', () => ({
  usePageAuthGate: () => ({ ready: true, loading: false, allowed: true }),
}));
jest.mock('@/hooks/useEndpoints', () => ({
  useEndpoints: () => ({ data: mockEndpoints, isLoading: false }),
}));
jest.mock('../../hooks/useRequirementInsightsData', () => ({
  useRequirementInsightsData: jest.fn(),
}));
jest.mock('../../hooks/useSpanInsightsData', () => {
  const insights = { summary: null, items: [], loading: false, error: null };
  return { useSpanInsightsData: () => insights };
});
jest.mock('../../utils/requirement-insights-utils', () => ({
  ...jest.requireActual('../../utils/requirement-insights-utils'),
  fetchNewestInsightsRunIds: jest.fn(),
}));
jest.mock('../RequirementInsightsView', () => ({
  __esModule: true,
  default: () => <div>Requirement results</div>,
}));
jest.mock('../SpanInsightsView', () => ({
  __esModule: true,
  default: () => <div>Span results</div>,
}));

const HEADING = 'Only development runs of Refund agent match your filters';

describe('InsightsPage for an endpoint with only development runs', () => {
  beforeEach(() => {
    jest
      .mocked(fetchNewestInsightsRunIds)
      .mockImplementation(async filters =>
        filters.includeDevRuns
          ? { ids: ['run-1'], total: 1 }
          : { ids: [], total: 0 }
      );
    jest.mocked(useRequirementInsightsData).mockImplementation(filters => ({
      ...NO_RESULTS,
      loading: false,
      error: null,
      noRuns: !filters.includeDevRuns,
    }));
  });

  it('says so, and shows the results once they are included', async () => {
    render(<InsightsPage initialEndpointId="ep-1" />);
    expect(await screen.findByRole('heading', { name: HEADING })).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Summarize insights' })
    ).toBeDisabled();

    await userEvent.click(
      screen.getByRole('button', { name: 'Include development runs' })
    );
    expect(screen.getByText('Requirement results')).toBeVisible();
    expect(screen.queryByText(HEADING)).not.toBeInTheDocument();
  });

  it('keeps the span view, which also counts production', async () => {
    render(<InsightsPage initialEndpointId="ep-1" />);
    await screen.findByRole('heading', { name: HEADING });
    await userEvent.click(screen.getByRole('tab', { name: 'By span' }));
    expect(screen.getByText('Span results')).toBeVisible();
    expect(screen.queryByText(HEADING)).not.toBeInTheDocument();
  });
});

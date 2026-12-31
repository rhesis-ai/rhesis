import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import type { GridColDef } from '@mui/x-data-grid';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import MetricDetailPageTabs from '../MetricDetailPageTabs';

let columns: GridColDef[] = [];
jest.mock('next-auth/react', () => ({
  useSession: () => ({ status: 'authenticated' }),
}));
jest.mock('@/components/common/Can', () => ({ useCan: () => true }));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/hooks/usePageAuthGate', () => ({
  usePageAuthGate: () => ({ ready: true }),
}));
jest.mock('@/hooks/useDetailTabNav', () => ({
  useDetailTabNav: () => ({ activeTab: 1, handleTabChange: jest.fn() }),
}));
jest.mock('../MetricDetailView', () => ({
  MetricDetailView: ({ tabBody }: { tabBody: React.ReactNode }) => tabBody,
}));
jest.mock('@/components/common/LinkedEntitiesGrid', () => ({
  __esModule: true,
  default: (props: { columns: GridColDef[] }) => {
    columns = props.columns;
    return null;
  },
}));

const requirements = [
  { id: 'open', name: 'Open', file_metric_ids: ['another'] },
  { id: 'filed', name: 'Filed', file_metric_ids: ['m1'] },
];

describe('MetricDetailPageTabs', () => {
  it.each([
    ['open', 1],
    ['filed', 0],
  ])('offers to unassign unless a file made the link: %s', (id, buttons) => {
    render(
      <MetricDetailPageTabs
        metricId="m1"
        initialMetric={{ id: 'm1', name: 'Metric' } as unknown as MetricDetail}
        initialRequirements={requirements as never}
      />
    );
    const actions = columns.find(c => c.field === 'actions');
    const row = requirements.find(r => r.id === id);
    render(<>{actions?.renderCell?.({ id, row } as never)}</>);
    expect(screen.queryAllByRole('button')).toHaveLength(buttons);
  });
});

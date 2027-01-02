import React from 'react';
import { render } from '@/test-utils';
import '@testing-library/jest-dom';
import type { GridColDef } from '@mui/x-data-grid';
import type { RequirementWithMetrics } from '@/utils/api-client/interfaces/requirement';
import RequirementLinkedMetrics from '../RequirementLinkedMetrics';

let columns: GridColDef[] = [];
let createNew: (() => void) | undefined;
const mockPush = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('@/components/common/AssignEntityDrawer', () => ({
  __esModule: true,
  default: (props: { onCreateNew?: () => void }) => {
    createNew = props.onCreateNew;
    return null;
  },
}));
jest.mock('@/components/common/Can', () => ({ useCan: () => true }));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/components/common/LinkedEntitiesGrid', () => ({
  __esModule: true,
  default: (props: { columns: GridColDef[] }) => {
    columns = props.columns;
    return null;
  },
}));

describe('RequirementLinkedMetrics', () => {
  it('offers to unassign only the metrics no file gives', () => {
    const metrics = [
      { id: 'mine', name: 'Mine' },
      { id: 'filed', name: 'Filed' },
    ];
    render(
      <RequirementLinkedMetrics
        requirement={
          {
            id: 'r1',
            name: 'Refunds once',
            metrics,
            file_metric_ids: ['filed'],
          } as unknown as RequirementWithMetrics
        }
      />
    );
    const actions = columns.find(c => c.field === 'actions');
    const { container, rerender } = render(<></>);
    const unassign = (id: string) => {
      const row = metrics.find(m => m.id === id);
      rerender(<>{actions?.renderCell?.({ id, row } as never)}</>);
      return container.querySelector('button');
    };
    expect(unassign('mine')).toBeInTheDocument();
    expect(unassign('filed')).not.toBeInTheDocument();
  });

  it('opens the metric form from "Create new", which needs a type', () => {
    render(
      <RequirementLinkedMetrics
        requirement={
          {
            id: 'r1',
            name: 'Refunds once',
            metrics: [],
          } as unknown as RequirementWithMetrics
        }
      />
    );
    createNew?.();
    expect(mockPush).toHaveBeenCalledWith('/metrics/new?type=custom-prompt');
  });
});

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import RenameBatchDrawer from '../RenameBatchDrawer';

const renameBatchMock = jest.fn().mockResolvedValue({});

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({
      renameBatch: renameBatchMock,
    }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

describe('RenameBatchDrawer — Enter during IME composition', () => {
  beforeEach(() => {
    renameBatchMock.mockClear();
  });

  it('saves on Enter only once the composition is over', async () => {
    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <RenameBatchDrawer
          batchId="batch-1"
          currentName="Original"
          open={true}
          onClose={jest.fn()}
        />
      </QueryClientProvider>
    );

    const input = screen.getByLabelText('Name');
    fireEvent.change(input, { target: { value: 'にほんご' } });

    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    await Promise.resolve();
    expect(renameBatchMock).not.toHaveBeenCalled();

    // Safari: the confirming Enter arrives after composition has ended.
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
    await Promise.resolve();
    expect(renameBatchMock).not.toHaveBeenCalled();

    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => {
      expect(renameBatchMock).toHaveBeenCalledWith('batch-1', 'にほんご');
    });
  });
});

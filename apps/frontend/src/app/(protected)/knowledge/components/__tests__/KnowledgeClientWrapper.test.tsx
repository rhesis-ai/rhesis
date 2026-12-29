import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import KnowledgeClientWrapper from '../KnowledgeClientWrapper';

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'tok', user: { id: 'u1', name: 'Alice' } },
    status: 'authenticated',
  }),
}));

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

// SourcesGrid owns the query and the loading/empty/populated decision
// itself — the wrapper's only job is to wire `canCreate`/`onCreateClick`
// through to it correctly.
jest.mock('../SourcesGrid', () => {
  return function MockSourcesGrid({
    canCreate,
    onCreateClick,
    onImportClick,
  }: {
    canCreate?: boolean;
    onCreateClick?: () => void;
    onImportClick?: () => void;
  }) {
    return (
      <>
        <button onClick={onCreateClick} disabled={!canCreate}>
          mock-upload-source
        </button>
        <button onClick={onImportClick}>mock-import</button>
      </>
    );
  };
});

jest.mock('../UploadSourceDrawer', () => {
  return function MockUploadSourceDrawer({ open }: { open: boolean }) {
    return open ? <div data-testid="upload-source-drawer" /> : null;
  };
});

jest.mock('../ToolImportDrawer', () => {
  return function MockToolImportDrawer({ open }: { open: boolean }) {
    return open ? <div data-testid="tool-import-drawer" /> : null;
  };
});

describe('KnowledgeClientWrapper', () => {
  it('passes canCreate through to the grid', () => {
    render(<KnowledgeClientWrapper />);
    expect(screen.getByText('mock-upload-source')).toBeEnabled();
  });

  it('opens the upload drawer when the grid invokes onCreateClick', async () => {
    render(<KnowledgeClientWrapper />);
    await userEvent.click(screen.getByText('mock-upload-source'));
    expect(screen.getByTestId('upload-source-drawer')).toBeInTheDocument();
  });

  it('opens the import drawer when the grid invokes onImportClick', async () => {
    render(<KnowledgeClientWrapper />);
    await userEvent.click(screen.getByText('mock-import'));
    expect(screen.getByTestId('tool-import-drawer')).toBeInTheDocument();
  });
});

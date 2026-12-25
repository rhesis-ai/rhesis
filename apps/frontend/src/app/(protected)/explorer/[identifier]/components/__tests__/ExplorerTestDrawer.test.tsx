import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ExplorerTestDrawer from '../ExplorerTestDrawer';
import type { Topic } from '@/utils/api-client/interfaces/explorer';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const mockGetTest = jest.fn();
const mockUseCan = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({ getTest: mockGetTest }),
  })),
}));

jest.mock('@/components/common/Can', () => ({
  useCan: (...args: unknown[]) => mockUseCan(...args),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'token', user: { id: 'u' } },
    status: 'authenticated',
  }),
}));

jest.mock('@/components/tests/spec-editor/TestConfigurationCard', () => ({
  __esModule: true,
  default: ({
    test,
    editable,
    onUpdate,
  }: {
    test: TestDetail;
    editable: boolean;
    onUpdate: () => void;
  }) => (
    <section aria-label="Test spec">
      <p>{test.id}</p>
      <p>{editable ? 'editable' : 'read only'}</p>
      <button type="button" onClick={onUpdate}>
        Save spec
      </button>
    </section>
  ),
}));

const topics = [
  { path: 'Billing', display_path: 'Billing' },
  { path: 'Other', display_path: 'Other' },
] as Topic[];

function renderDrawer(
  overrides: Partial<React.ComponentProps<typeof ExplorerTestDrawer>> = {}
) {
  const props = {
    open: true,
    testId: '11111111-1111-4111-8111-111111111111',
    topic: 'Billing',
    topics,
    onClose: jest.fn(),
    onChanged: jest.fn(),
    onMove: jest.fn(),
    ...overrides,
  };
  return { ...render(<ExplorerTestDrawer {...props} />), props };
}

describe('ExplorerTestDrawer', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockUseCan.mockReturnValue(true);
    mockGetTest.mockResolvedValue({
      id: '11111111-1111-4111-8111-111111111111',
      created_at: '',
      updated_at: '',
    } as TestDetail);
  });

  it('opens the test in the spec editor', async () => {
    const { baseElement } = renderDrawer();

    expect(
      await screen.findByText('11111111-1111-4111-8111-111111111111')
    ).toBeInTheDocument();
    expect(screen.getByText('editable')).toBeInTheDocument();
    expect(mockGetTest).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111'
    );
    expect(await axe(baseElement)).toHaveNoViolations();
  });

  it('reloads the test and its row after a save', async () => {
    const { props } = renderDrawer();
    fireEvent.click(await screen.findByRole('button', { name: 'Save spec' }));

    await waitFor(() => expect(mockGetTest).toHaveBeenCalledTimes(2));
    expect(props.onChanged).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111'
    );
  });

  it('moves the test to another topic', async () => {
    const { props } = renderDrawer();
    fireEvent.change(screen.getByLabelText('Topic'), {
      target: { value: 'Other' },
    });
    expect(props.onMove).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111',
      'Other'
    );
    await screen.findByText('11111111-1111-4111-8111-111111111111');
  });

  it('keeps the test it shows when an earlier load answers late', async () => {
    const first = '11111111-1111-4111-8111-111111111111';
    const second = '22222222-2222-4222-8222-222222222222';
    const testOf = (id: typeof first) =>
      ({ id, created_at: '', updated_at: '' }) as TestDetail;
    let answerFirst: () => void = () => {};
    mockGetTest.mockImplementation(
      (id: typeof first) =>
        new Promise<TestDetail>(resolve => {
          if (id === first) answerFirst = () => resolve(testOf(first));
          else resolve(testOf(id));
        })
    );
    const { rerender, props } = renderDrawer({ testId: first });
    rerender(<ExplorerTestDrawer {...props} testId={second} />);
    expect(await screen.findByText(second)).toBeInTheDocument();

    answerFirst();
    await waitFor(() => expect(screen.getByText(second)).toBeInTheDocument());
    expect(screen.queryByText(first)).not.toBeInTheDocument();
  });

  it('shows the test read only without the right to edit tests', async () => {
    mockUseCan.mockReturnValue(false);
    renderDrawer();
    expect(await screen.findByText('read only')).toBeInTheDocument();
    expect(screen.getByLabelText('Topic')).toBeDisabled();
  });
});

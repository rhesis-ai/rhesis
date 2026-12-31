import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import CodeEvaluation from '../CodeEvaluation';

const mockUpdate = jest.fn();
const mockShow = jest.fn();
const mockGet = jest.fn();
let mockRunner = true;

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({ updateMetric: mockUpdate, getMetric: mockGet }),
  })),
}));
jest.mock('@/contexts/FeaturesContext', () => ({
  useCodeRunnerEnabled: () => mockRunner,
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
jest.mock('../../components/PythonEditor', () => ({
  __esModule: true,
  default: ({ value }: { value: string }) => <pre>{value}</pre>,
}));
jest.mock('../../components/CodeFields', () => ({
  __esModule: true,
  default: ({
    onChange,
    saveError,
    onWritingChange,
  }: {
    onChange: (code: string) => void;
    saveError?: string | null;
    onWritingChange?: (writing: boolean) => void;
  }) => (
    <>
      <button onClick={() => onChange('def evaluate(output): return False')}>
        change code
      </button>
      <button onClick={() => onWritingChange?.(true)}>start writing</button>
      {saveError}
    </>
  ),
}));

const CODE = 'def evaluate(output): return 1';

function show(review: Record<string, unknown> | null = null, editable = true) {
  const metric = {
    id: 'm-1',
    class_name: 'CodeMetric',
    config: { code: CODE, target: { on: 'turn' }, code_review: review },
  } as unknown as MetricDetail;
  return render(
    <CodeEvaluation metric={metric} editable={editable} onSaved={jest.fn()} />
  );
}

beforeEach(() => {
  jest.clearAllMocks();
  mockUpdate.mockResolvedValue({ warnings: [] });
  mockRunner = true;
});

describe('CodeEvaluation', () => {
  it('shows the code', async () => {
    const { container } = show({ verdict: 'ok' });
    expect(screen.getByText(CODE)).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows what the review found', async () => {
    const { container } = show({
      verdict: 'suspicious',
      findings: [{ line: 3, reason: 'Reads the call stack' }],
    });
    expect(screen.getByText(/Line 3: Reads the call stack/)).toBeVisible();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when the code was not reviewed, and why', () => {
    show({
      verdict: 'not_reviewed',
      reason: 'The review model did not answer',
    });
    expect(screen.getByText('Not reviewed')).toBeVisible();
    expect(screen.getByText(/The review model did not answer/)).toBeVisible();
  });

  it('warns when this install can not run code', () => {
    mockRunner = false;
    show();
    expect(screen.getByRole('alert')).toHaveTextContent(/no code runner/);
  });

  it('keeps the target when it saves the code', async () => {
    show();
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    await userEvent.click(screen.getByText('change code'));
    await userEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockUpdate).toHaveBeenCalled());
    expect(mockUpdate.mock.calls[0][1]).toMatchObject({
      config: {
        code: 'def evaluate(output): return False',
        target: { on: 'turn' },
      },
    });
  });

  it('can not save while AI is still writing the code', async () => {
    show();
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    await userEvent.click(screen.getByText('change code'));
    await userEvent.click(screen.getByText('start writing'));
    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
  });

  it('says when the saved code failed on the example', async () => {
    mockUpdate.mockResolvedValue({ warnings: ['Line 2: KeyError'] });
    show();
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    await userEvent.click(screen.getByText('change code'));
    await userEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() =>
      expect(mockShow).toHaveBeenCalledWith(
        'Code updated. Line 2: KeyError',
        expect.objectContaining({ severity: 'warning' })
      )
    );
  });

  it('stays open with the reason when the code is refused', async () => {
    mockUpdate.mockRejectedValue(new Error('It looks unsafe'));
    show();
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    await userEvent.click(screen.getByText('change code'));
    await userEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(await screen.findByText(/It looks unsafe/)).toBeVisible();
  });
});

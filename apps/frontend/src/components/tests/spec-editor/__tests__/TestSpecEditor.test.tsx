/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import shapes from '../../../../../../../tests/fixtures/test_shapes.json';
import TestSpecEditor from '../TestSpecEditor';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const SHAPES = shapes as unknown as Record<string, TestSpec>;

// Axe over a whole editor is slow on a loaded CI runner.
jest.setTimeout(30000);
const mockSave = jest.fn();
const mockShow = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: jest.fn() }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
jest.mock('@/hooks/useFiles', () => ({
  useFiles: () => ({
    files: [
      {
        id: '00000000-0000-4000-8000-0000000000f1',
        filename: 'receipt.pdf',
        content_type: 'application/pdf',
        size_bytes: 1200,
      },
    ],
    isLoading: false,
    totalSizeBytes: 1200,
    uploadFiles: jest.fn(),
    deleteFile: jest.fn(),
  }),
}));
jest.mock('@/components/common/MultiFileUpload', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/common/FileAttachmentList', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/utils/api-client/test-spec-api', () => {
  const actual = jest.requireActual('@/utils/api-client/test-spec-api');
  return { ...actual, saveTestSpec: (...args: any[]) => mockSave(...args) };
});
// The metric dialog's target builder reads the project; the dialog itself is tested apart.
jest.mock('@/app/(protected)/metrics/components/MetricTargetBuilder', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({ data: { targets: [], operators: [] } }),
}));

function testOf(spec: TestSpec): TestDetail {
  return { id: 'test-1', ...spec } as unknown as TestDetail;
}

function renderEditor(spec: TestSpec, editable = true) {
  return render(<TestSpecEditor test={testOf(spec)} editable={editable} />);
}

async function startEditing() {
  fireEvent.click(screen.getByRole('button', { name: /edit/i }));
  await screen.findByRole('button', { name: /add a turn/i });
}

beforeEach(() => {
  mockSave.mockReset().mockResolvedValue(undefined);
  mockShow.mockReset();
});

describe('TestSpecEditor', () => {
  it.each(Object.keys(SHAPES))(
    'shows the %s shape with no axe violations',
    async name => {
      const { container } = renderEditor(SHAPES[name]);
      expect(await axe(container)).toHaveNoViolations();
    }
  );

  it.each(Object.keys(SHAPES))(
    'edits the %s shape with no axe violations',
    async name => {
      const { container } = renderEditor(SHAPES[name]);
      await startEditing();
      expect(await axe(container)).toHaveNoViolations();
    }
  );

  it('shows a given turn as history, not as something expected', () => {
    renderEditor(SHAPES.given_history);
    expect(screen.getAllByText('Given history')).toHaveLength(2);
    expect(screen.getAllByText('Assistant replied')).toHaveLength(2);
    expect(screen.getByText('To 12 Rue de Rivoli, Paris.')).toBeInTheDocument();
  });

  it('greys given turns the endpoint cannot take and says why, with no axe violations', async () => {
    const { container } = render(
      <TestSpecEditor
        test={testOf(SHAPES.given_history)}
        editable={false}
        historyRefused
      />
    );
    // Two given turns, each with the caption; the sent turn has none.
    expect(
      screen.getAllByText(/This endpoint can't take message history/)
    ).toHaveLength(2);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('lists a turn metric under its turn', () => {
    renderEditor(SHAPES.metric_on_turn);
    const turn2 = screen.getByRole('region', { name: 'Turn 2' });
    expect(
      within(turn2).getByText('Turn 2 stays friendly')
    ).toBeInTheDocument();
    const turn1 = screen.getByRole('region', { name: 'Turn 1' });
    expect(within(turn1).queryByText('Turn 2 stays friendly')).toBeNull();
  });

  it('saves a new turn appended to a one-turn test', async () => {
    renderEditor(SHAPES.one_turn);
    await startEditing();
    fireEvent.click(screen.getByRole('button', { name: /add a turn/i }));
    const inputs = screen.getAllByRole('textbox', {
      name: /what the user says/i,
    });
    fireEvent.change(inputs[1], { target: { value: 'And Germany?' } });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    const [, spec] = mockSave.mock.calls[0];
    expect(spec.turns.map((t: any) => t.input)).toEqual([
      'What is the capital of France?',
      'And Germany?',
    ]);
    expect(spec.turns[0].expect.response).toBe('Paris');
  });

  it('refuses to save a blank turn and says why, with no axe violations', async () => {
    const { container } = renderEditor(SHAPES.one_turn);
    await startEditing();
    fireEvent.click(screen.getByRole('button', { name: /add a turn/i }));
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(
      await screen.findByText('Turn 2.input: write what the user says')
    ).toBeInTheDocument();
    expect(mockSave).not.toHaveBeenCalled();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('turns a turn into given history, dropping its expectations', async () => {
    renderEditor(SHAPES.one_turn);
    await startEditing();
    fireEvent.click(screen.getByLabelText('Given history'));
    fireEvent.change(
      screen.getByRole('textbox', { name: 'Assistant replied' }),
      { target: { value: 'Paris.' } }
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][1].turns[0]).toEqual({
      input: 'What is the capital of France?',
      files: [],
      reply: 'Paris.',
      expect: {},
    });
  });

  it('only lets the simulation on with a goal', async () => {
    renderEditor(SHAPES.one_turn);
    await startEditing();
    const toggle = screen.getByRole('checkbox', { name: 'Simulation' });
    expect(toggle).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox', { name: 'Goal' }), {
      target: { value: 'Learn two capitals' },
    });
    expect(toggle).toBeEnabled();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    const [, spec] = mockSave.mock.calls[0];
    expect(spec.simulation).toEqual({ max_turns: 10 });
    expect(spec.expect.goal).toBe('Learn two capitals');
  });

  it('moves a turn and its pinned metric together', async () => {
    renderEditor(SHAPES.metric_on_turn);
    await startEditing();
    fireEvent.click(screen.getByRole('button', { name: 'Move up: Turn 2' }));
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    const [, spec] = mockSave.mock.calls[0];
    expect(spec.turns[0].input).toBe(
      'Which one is cheapest for a team of five?'
    );
    expect(spec.metrics[0].target.where[0].value).toBe(0);
  });

  it('is read-only without the update affordance', () => {
    renderEditor(SHAPES.one_turn, false);
    expect(screen.queryByRole('button', { name: /edit/i })).toBeNull();
  });

  it('drops the metrics of a turn made given history', async () => {
    renderEditor(SHAPES.metric_on_turn);
    await startEditing();
    fireEvent.click(screen.getAllByLabelText('Given history')[1]);
    fireEvent.change(
      screen.getByRole('textbox', { name: 'Assistant replied' }),
      { target: { value: 'Team costs 50.' } }
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][1].metrics).toEqual([]);
  });
});

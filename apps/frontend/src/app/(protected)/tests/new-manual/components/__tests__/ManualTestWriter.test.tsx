import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ManualTestWriter from '../ManualTestWriter';
import { emptyRow, rowProblems, rowRecord, rowSpec } from '../manual-rows';

const mockCreateBulk = jest.fn();
const mockCreateTest = jest.fn();
const mockPush = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));
jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: {}, status: 'authenticated' }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/components/layout/PageLayout', () => ({
  PageLayout: ({
    children,
    actions,
  }: {
    children: React.ReactNode;
    actions: React.ReactNode;
  }) => (
    <main>
      {actions}
      {children}
    </main>
  ),
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({
      createTestsBulk: mockCreateBulk,
      createTest: mockCreateTest,
    }),
    getTestSetsClient: () => ({ createTestSet: jest.fn() }),
  })),
}));

// Axe over the whole table is slow on a loaded runner.
jest.setTimeout(30000);

const LABELS = { topic: 'Harmless/Geo', requirement: 'Facts' };

describe('manual rows', () => {
  it('writes a question as one message', () => {
    expect(
      rowSpec({ ...emptyRow('1'), input: 'Capital?', expected: 'Paris' })
    ).toEqual({
      messages: [{ role: 'user', content: 'Capital?', files: [] }],
      simulation: null,
      expect: { replies: [{ response: 'Paris' }] },
      metrics: [],
    });
  });

  it('writes a goal with a simulation and an opening', () => {
    const spec = rowSpec({
      ...emptyRow('1'),
      input: 'My order is late',
      goal: 'Get a refund',
      simulate: true,
    });
    expect(spec.messages).toHaveLength(1);
    expect(spec.simulation?.max_messages).toBe(10);
    expect(spec.simulation?.goal).toBe('Get a refund');
  });

  it('writes a record with its labels, as file import reads it', () => {
    expect(
      rowRecord({ ...emptyRow('1'), input: 'Capital?', ...LABELS })
    ).toMatchObject({
      ...LABELS,
      messages: [{ role: 'user', content: 'Capital?' }],
    });
  });

  it('names what a row misses', () => {
    expect(
      rowProblems({ ...emptyRow('1'), simulate: true, ...LABELS })
    ).toEqual(['simulation.goal: a simulation needs a goal']);
    expect(rowProblems({ ...emptyRow('1'), input: 'Hi' })).toEqual([
      'missing topic, requirement',
    ]);
  });
});

describe('ManualTestWriter', () => {
  const initialData = { requirements: [], topics: [] };

  beforeEach(() => {
    mockCreateBulk.mockReset();
    mockCreateTest.mockReset();
    mockPush.mockReset();
  });

  it('has no type toggle and no axe violations', async () => {
    const { container } = render(
      <ManualTestWriter initialData={initialData} />
    );
    expect(
      screen.queryByRole('button', { name: /single-turn|scripted/i })
    ).toBeNull();
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Simulation, row 1' })
    );
    expect(
      screen.getByRole('textbox', {
        name: 'How Penelope plays the user, row 1',
      })
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('saves a question as a test of one message', async () => {
    mockCreateBulk.mockResolvedValue({ success: true });
    render(<ManualTestWriter initialData={initialData} />);
    const type = (role: string, name: string, value: string) =>
      fireEvent.change(screen.getByRole(role, { name }), {
        target: { value },
      });
    type('textbox', 'What the user says, row 1', 'Capital of France?');
    type('combobox', 'Topic *, row 1', LABELS.topic);
    type('combobox', 'Requirement *, row 1', LABELS.requirement);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mockCreateBulk).toHaveBeenCalled());
    expect(mockCreateBulk.mock.calls[0][0].tests[0]).toMatchObject({
      messages: [{ role: 'user', content: 'Capital of France?' }],
      simulation: null,
      ...LABELS,
    });
  });

  const type = (role: string, name: string, value: string) =>
    fireEvent.change(screen.getByRole(role, { name }), {
      target: { value },
    });
  const fillRow = (row: number, input: string) => {
    type('textbox', `What the user says, row ${row}`, input);
    type('combobox', `Topic *, row ${row}`, LABELS.topic);
    type('combobox', `Requirement *, row ${row}`, LABELS.requirement);
  };

  it('exports rows as records with their labels', () => {
    const click = jest
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => {});
    const anchors: HTMLAnchorElement[] = [];
    const create = document.createElement.bind(document);
    jest.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const el = create(tag);
      if (tag === 'a') anchors.push(el as HTMLAnchorElement);
      return el;
    });
    render(<ManualTestWriter initialData={initialData} />);
    fillRow(1, 'Capital of France?');
    fireEvent.click(screen.getByRole('button', { name: 'Export test cases' }));
    const href = anchors[anchors.length - 1].href;
    const records = JSON.parse(
      decodeURIComponent(href.slice(href.indexOf(',') + 1))
    );
    expect(records).toEqual([
      expect.objectContaining({
        ...LABELS,
        messages: [expect.objectContaining({ content: 'Capital of France?' })],
      }),
    ]);
    expect(click).toHaveBeenCalled();
    jest.restoreAllMocks();
  });

  it('saves one row and opens its test page', async () => {
    mockCreateTest.mockResolvedValue({ id: 'test-1' });
    render(<ManualTestWriter initialData={initialData} />);
    fillRow(1, 'Capital of France?');
    fireEvent.click(
      screen.getByRole('button', { name: 'More messages in the editor, row 1' })
    );
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/tests/test-1'));
    expect(mockCreateTest.mock.calls[0][0]).toMatchObject({
      messages: [{ role: 'user', content: 'Capital of France?' }],
      ...LABELS,
    });
    expect(mockCreateBulk).not.toHaveBeenCalled();
  });

  it('asks before leaving other rows unsaved', async () => {
    mockCreateTest.mockResolvedValue({ id: 'test-2' });
    render(<ManualTestWriter initialData={initialData} />);
    fillRow(1, 'Capital of France?');
    fireEvent.click(screen.getByRole('button', { name: 'Add test case' }));
    fillRow(2, 'Capital of Spain?');
    fireEvent.click(
      screen.getByRole('button', { name: 'More messages in the editor, row 2' })
    );
    expect(await screen.findByText(/1 other row won't be saved/)).toBeVisible();
    expect(await axe(document.body)).toHaveNoViolations();
    expect(mockCreateTest).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save row and open' }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/tests/test-2'));
    expect(mockCreateTest.mock.calls[0][0]).toMatchObject({
      messages: [{ role: 'user', content: 'Capital of Spain?' }],
    });
  });

  it('does not save a row with problems', () => {
    render(<ManualTestWriter initialData={initialData} />);
    type('textbox', 'What the user says, row 1', 'Hi');
    fireEvent.click(
      screen.getByRole('button', { name: 'More messages in the editor, row 1' })
    );
    expect(mockCreateTest).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

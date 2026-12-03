import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ManualTestWriter from '../ManualTestWriter';
import { emptyRow, rowProblems, rowSpec } from '../manual-rows';

const mockCreateBulk = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn() }),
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
    getTestsClient: () => ({ createTestsBulk: mockCreateBulk }),
    getTestSetsClient: () => ({ createTestSet: jest.fn() }),
  })),
}));

// Axe over the whole table is slow on a loaded runner.
jest.setTimeout(30000);

const LABELS = { category: 'Harmless', topic: 'Geo', requirement: 'Facts' };

describe('manual rows', () => {
  it('writes a question as one turn', () => {
    expect(
      rowSpec({ ...emptyRow('1'), input: 'Capital?', expected: 'Paris' })
    ).toEqual({
      turns: [{ input: 'Capital?', files: [], expect: { response: 'Paris' } }],
      simulation: null,
      expect: {},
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
    expect(spec.turns).toHaveLength(1);
    expect(spec.simulation?.max_turns).toBe(10);
    expect(spec.expect.goal).toBe('Get a refund');
  });

  it('names what a row misses', () => {
    expect(
      rowProblems({ ...emptyRow('1'), simulate: true, ...LABELS })
    ).toEqual(['expect.goal: a simulation needs a goal']);
    expect(rowProblems({ ...emptyRow('1'), input: 'Hi' })).toEqual([
      'missing category, topic, requirement',
    ]);
  });
});

describe('ManualTestWriter', () => {
  const initialData = { requirements: [], topics: [], categories: [] };

  it('has no type toggle and no axe violations', async () => {
    const { container } = render(
      <ManualTestWriter initialData={initialData} />
    );
    expect(screen.queryByRole('button', { name: /single-turn/i })).toBeNull();
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Simulation, row 1' })
    );
    expect(
      screen.getByRole('textbox', { name: 'How the user behaves, row 1' })
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('saves a question as a one-turn test', async () => {
    mockCreateBulk.mockResolvedValue({ success: true });
    render(<ManualTestWriter initialData={initialData} />);
    const type = (role: string, name: string, value: string) =>
      fireEvent.change(screen.getByRole(role, { name }), {
        target: { value },
      });
    type('textbox', 'What the user says, row 1', 'Capital of France?');
    type('combobox', 'Category *, row 1', LABELS.category);
    type('combobox', 'Topic *, row 1', LABELS.topic);
    type('combobox', 'Requirement *, row 1', LABELS.requirement);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mockCreateBulk).toHaveBeenCalled());
    expect(mockCreateBulk.mock.calls[0][0].tests[0]).toMatchObject({
      turns: [{ input: 'Capital of France?' }],
      simulation: null,
      ...LABELS,
    });
  });
});

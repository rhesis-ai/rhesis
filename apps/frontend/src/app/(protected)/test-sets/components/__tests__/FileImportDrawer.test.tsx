import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import FileImportDrawer from '../FileImportDrawer';

const mockAnalyzeFile = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getImportClient: () => ({
      analyzeFile: mockAnalyzeFile,
      cancelImport: jest.fn(),
    }),
  })),
}));

describe('FileImportDrawer', () => {
  beforeEach(() => {
    mockAnalyzeFile.mockResolvedValue({
      import_id: 'imp-1',
      headers: ['question', 'messages', 'goal'],
      sample_rows: [],
      suggested_mapping: {
        question: 'input',
        messages: 'messages',
        goal: 'goal',
      },
      confidence: 0.5,
      llm_available: false,
    });
  });

  it('is named by its title and passes axe', async () => {
    const { baseElement } = render(
      <FileImportDrawer open onClose={jest.fn()} />
    );

    expect(
      screen.getByRole('dialog', { name: 'Import Test Set from File' })
    ).toBeInTheDocument();
    expect(await axe(baseElement)).toHaveNoViolations();
  });

  it('maps columns to what the user says, messages and the goal', async () => {
    const { container } = render(<FileImportDrawer open onClose={jest.fn()} />);
    const file = new File(['question,messages,goal\n'], 'tests.csv', {
      type: 'text/csv',
    });
    const input = container.ownerDocument.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });

    const field = await screen.findByRole('combobox', {
      name: 'Target field for question',
    });
    expect(field).toHaveTextContent('What the user says');
    expect(
      screen.getByRole('combobox', { name: 'Target field for messages' })
    ).toHaveTextContent('Messages (JSON)');

    fireEvent.mouseDown(field);
    const options = within(await screen.findByRole('listbox'))
      .getAllByRole('option')
      .map(option => option.textContent);
    expect(options).toEqual(
      expect.arrayContaining([
        'Goal',
        'Has simulation',
        'Expected Tool Calls (JSON)',
        'Metrics (JSON)',
        'Category',
      ])
    );
    expect(options).not.toContain('Prompt Content');
  });

  it('shows record keys mapped to themselves as mapped', async () => {
    mockAnalyzeFile.mockResolvedValue({
      import_id: 'imp-2',
      headers: ['simulation', 'expect', 'test_parameters', 'test_type'],
      sample_rows: [],
      suggested_mapping: {
        simulation: 'simulation',
        expect: 'expect',
        test_parameters: 'test_parameters',
        test_type: 'test_type',
      },
      confidence: 1,
      llm_available: false,
    });
    const { container } = render(<FileImportDrawer open onClose={jest.fn()} />);
    const input = container.ownerDocument.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(['{}'], 'tests.json')] },
    });

    expect(
      await screen.findByRole('combobox', {
        name: 'Target field for simulation',
      })
    ).toHaveTextContent('Simulation (JSON)');
    expect(
      screen.getByRole('combobox', { name: 'Target field for expect' })
    ).toHaveTextContent('Expect (JSON)');
    expect(
      screen.getByRole('combobox', { name: 'Target field for test_parameters' })
    ).toHaveTextContent('Test Parameters (JSON)');
    // A key the list doesn't name still shows as mapped, not as (skip).
    expect(
      screen.getByRole('combobox', { name: 'Target field for test_type' })
    ).toHaveTextContent('test_type');
  });
});

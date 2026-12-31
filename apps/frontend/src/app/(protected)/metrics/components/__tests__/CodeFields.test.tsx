import * as React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import CodeFields from '../CodeFields';
import { codeError, STARTER_CODE } from '@/utils/code-metric';

const mockTry = jest.fn();
const mockGenerate = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      tryMetricCode: mockTry,
      generateMetricCode: mockGenerate,
    }),
  })),
}));

let mockProject: { id: string } | null = { id: 'project-1' };
jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: mockProject }),
}));
jest.mock('@/utils/active-project', () => ({
  readActiveProjectId: () => null,
}));

// Monaco doesn't run in jsdom.
jest.mock('../PythonEditor', () => ({
  __esModule: true,
  default: ({
    value,
    onChange,
    locked,
    problem,
  }: {
    value: string;
    onChange: (v: string) => void;
    locked?: boolean;
    problem?: { line: number } | null;
  }) => (
    <>
      <textarea
        aria-label="Python code"
        value={value}
        readOnly={locked}
        onChange={e => onChange(e.target.value)}
      />
      {problem && <span data-testid="problem-line">{problem.line}</span>}
    </>
  ),
}));

const ROW = {
  trace_id: 'trace-1',
  input: 'Hi',
  output: 'Hello',
  is_successful: true,
  reason: 'Polite',
  stdout: '',
  error: null,
};
const FAILED = {
  ...ROW,
  is_successful: null,
  reason: null,
  error: { type: 'KeyError', message: 'x', line: 2 },
};

function Form(props: Partial<React.ComponentProps<typeof CodeFields>>) {
  const [code, setCode] = React.useState(STARTER_CODE);
  return (
    <CodeFields
      code={code}
      onChange={setCode}
      target={{ on: 'turn' }}
      {...props}
    />
  );
}

function show(props: Partial<React.ComponentProps<typeof CodeFields>> = {}) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Form {...props} />
    </QueryClientProvider>
  );
}

const tryIt = () => screen.getByRole('button', { name: 'Try it' });

beforeEach(() => {
  jest.clearAllMocks();
  mockProject = { id: 'project-1' };
});

describe('CodeFields', () => {
  it('runs the code on recent results and shows what it did', async () => {
    mockTry.mockResolvedValue({ rows: [ROW], example: false });
    const { container } = show();
    await userEvent.click(tryIt());

    const results = await screen.findByTestId('code-try-results');
    expect(mockTry).toHaveBeenCalledWith({
      project_id: 'project-1',
      code: STARTER_CODE,
      target: { on: 'turn' },
    });
    expect(within(results).getByText('Passed')).toBeVisible();
    expect(within(results).getByText('Polite')).toBeVisible();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('marks the line of an error and has the model fix it', async () => {
    mockTry.mockResolvedValue({ rows: [FAILED], example: true });
    mockGenerate.mockResolvedValue({
      code: 'def evaluate(output): return 1',
      explanation: 'Fixed',
    });
    show();
    await userEvent.type(screen.getByLabelText('Python code'), '# mine');
    await userEvent.click(tryIt());

    expect(await screen.findByText('Line 2: KeyError: x')).toBeVisible();
    expect(screen.getByTestId('problem-line')).toHaveTextContent('2');
    expect(screen.getByText(/made-up support conversation/)).toBeVisible();

    await userEvent.click(screen.getByRole('button', { name: 'Fix with AI' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Python code')).toHaveValue(
        'def evaluate(output): return 1'
      )
    );
    expect(mockGenerate.mock.calls[0][0]).toMatchObject({
      error: 'Line 2: KeyError: x',
      current_code: `${STARTER_CODE}# mine`,
    });
    // The results are for the old code now.
    expect(screen.getByText(/You changed the metric since/)).toBeVisible();
    expect(screen.queryByTestId('problem-line')).not.toBeInTheDocument();
  });

  it('locks the code while AI writes, and drops it once the form is closed', async () => {
    let answer: (written: object) => void = () => {};
    mockTry.mockResolvedValue({ rows: [FAILED], example: true });
    mockGenerate.mockReturnValue(
      new Promise(resolve => {
        answer = resolve;
      })
    );
    const onChange = jest.fn();
    const onWritingChange = jest.fn();
    const { unmount } = show({ onChange, onWritingChange });
    await userEvent.click(tryIt());
    await userEvent.click(
      await screen.findByRole('button', { name: 'Fix with AI' })
    );
    await waitFor(() =>
      expect(screen.getByLabelText('Python code')).toHaveAttribute('readonly')
    );
    // So the form keeps Save and Next off meanwhile.
    expect(onWritingChange).toHaveBeenLastCalledWith(true);
    unmount();
    expect(onWritingChange).toHaveBeenLastCalledWith(false);
    answer({ code: 'def evaluate(output): return 1', explanation: 'Fixed' });
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(onChange).not.toHaveBeenCalled();
  });

  it('writes the code from a description, without sending the starter code', async () => {
    mockGenerate.mockResolvedValue({
      code: 'def evaluate(): 1',
      explanation: 'Checks for JSON',
    });
    show();
    await userEvent.click(
      screen.getByRole('button', { name: 'Write with AI' })
    );
    const panel = await screen.findByRole('dialog', {
      name: 'Write the code with AI',
    });
    const write = within(panel).getByRole('button', { name: 'Write code' });
    expect(write).toBeDisabled();
    expect(await axe(panel)).toHaveNoViolations();
    await userEvent.type(
      within(panel).getByLabelText('What should it check?'),
      'Is it JSON?'
    );
    await userEvent.click(write);

    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    );
    expect(mockGenerate.mock.calls[0][0]).toEqual({
      project_id: 'project-1',
      description: 'Is it JSON?',
      target: { on: 'turn' },
    });
    expect(screen.getByText('Checks for JSON')).toBeVisible();
    // There is code now, so the panel asks what to change.
    await userEvent.click(
      screen.getByRole('button', { name: 'Change with AI' })
    );
    expect(await screen.findByLabelText('What should change?')).toHaveValue('');
  });

  it('keeps the panel and what was typed when AI fails', async () => {
    mockGenerate.mockRejectedValue(new Error('Model is down'));
    show();
    await userEvent.click(
      screen.getByRole('button', { name: 'Write with AI' })
    );
    const field = await screen.findByLabelText('What should it check?');
    await userEvent.type(field, 'Is it JSON?');
    await userEvent.click(screen.getByRole('button', { name: 'Write code' }));
    expect(await screen.findByText(/Model is down/)).toBeVisible();
    expect(field).toHaveValue('Is it JSON?');
  });

  it('says why the code could not be run', async () => {
    mockTry.mockRejectedValue(new Error('Code runner not configured'));
    show();
    await userEvent.click(tryIt());
    expect(await screen.findByText(/not configured/)).toBeVisible();
  });

  it('needs a project to try the code', () => {
    mockProject = null;
    show();
    expect(tryIt()).toBeDisabled();
    expect(screen.getByText(/Select a project/)).toBeVisible();
  });

  it('shows why the code was refused', async () => {
    const scrollIntoView = jest.fn();
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scrollIntoView;
    try {
      const { container } = show({ saveError: 'Line 2: Opens a socket' });
      expect(screen.getByRole('alert')).toHaveTextContent('Opens a socket');
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'center' });
      expect(await axe(container)).toHaveNoViolations();
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });
});

describe('what the form explains', () => {
  it('explains what the code gets, returns and can use, once asked', async () => {
    const { container } = show();
    expect(screen.getByText('return True')).not.toBeVisible();
    const toggle = screen.getByRole('button', {
      name: 'What it receives, returns and can import',
    });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await waitFor(() => expect(screen.getByText('return True')).toBeVisible());
    const help = screen.getByTestId('code-contract');
    ['expectations', 'sqlglot', '5 seconds', 'network'].forEach(part =>
      expect(help).toHaveTextContent(part)
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('checks in the browser', () => {
  it.each([
    ['', /required/],
    ['def nope(): pass', /evaluate/],
    [`def evaluate(output): 1\n${'é'.repeat(10_000)}`, /too long/],
  ])('refuses %#', (code, message) => {
    expect(codeError(code)).toMatch(message);
  });
});

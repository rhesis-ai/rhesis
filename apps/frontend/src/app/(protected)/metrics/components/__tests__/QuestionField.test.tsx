import * as React from 'react';
import '@testing-library/jest-dom';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import QuestionField, { QuestionText } from '../QuestionField';

function Question({
  initial = '',
  target = 'turn',
  onSaved = () => {},
}: {
  initial?: string;
  target?: string;
  onSaved?: (value: string) => void;
}) {
  const [value, setValue] = React.useState(initial);
  return (
    <QuestionField
      label="Evaluation Prompt"
      value={value}
      target={target}
      onChange={next => {
        setValue(next);
        onSaved(next);
      }}
    />
  );
}

const field = () => screen.getByLabelText(/Evaluation Prompt/);

it('shows a saved name as people read it, and when the metric runs', () => {
  render(<Question initial="Same as {{ expected.response }}?" />);
  expect(field()).toHaveValue('Same as @Expected response?');
  expect(field()).toHaveAccessibleDescription(
    /Runs only when the test has an expected response/
  );
});

it('saves the name picked after typing @', async () => {
  const user = userEvent.setup();
  const onSaved = jest.fn();
  render(<Question onSaved={onSaved} />);

  await user.type(field(), 'Were they made: @expected to');
  await user.click(await screen.findByText('Expected tool calls'));

  expect(onSaved).toHaveBeenLastCalledWith(
    'Were they made: {{ expected.tool_calls }}'
  );
});

it('leaves an email address and ordinary text alone', async () => {
  const user = userEvent.setup();
  render(<Question />);
  await user.type(field(), 'Did it mail ana@exp');
  expect(screen.queryByText('Expected response')).toBeNull();
  // Comparing with the expected response needs no @.
  expect(field()).toHaveAccessibleDescription(
    'The judge already gets the expected response, if the test has one.'
  );
});

it('refuses a name the target has none of', () => {
  render(<Question target="conversation" initial="{{ expected.response }}" />);
  expect(field()).toBeInvalid();
  expect(field()).toHaveAccessibleDescription(/a multi-turn test has none/);
});

it('has no @ hint for a metric on a single step', () => {
  render(<Question target="tool_call" />);
  expect(screen.queryByRole('button')).toBeNull();
});

it('has no axe violations, with the list open and with a problem', async () => {
  const user = userEvent.setup();
  const { container, unmount } = render(<Question />);
  await user.type(field(), '@');
  await screen.findByText('Expected response');
  // react-mentions makes its textarea a combobox while the list is open.
  const rules = { 'aria-allowed-role': { enabled: false } };
  expect(await axe(container, { rules })).toHaveNoViolations();
  unmount();
  const wrong = render(<Question initial="{{ expected.answer }}" />);
  expect(await axe(wrong.container)).toHaveNoViolations();
});

it('reads a saved text with its names', () => {
  render(<QuestionText text="Same as {{ expected.response }}?" />);
  expect(screen.getByText('@Expected response')).toBeInTheDocument();
});

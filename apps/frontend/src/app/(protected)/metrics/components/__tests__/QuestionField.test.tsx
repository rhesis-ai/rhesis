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

it('shows a saved name as people read it', () => {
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

it('finds context by the word documents', async () => {
  const user = userEvent.setup();
  render(<Question />);
  await user.type(field(), '@doc');
  expect(await screen.findByText('Expected context')).toBeInTheDocument();
  expect(screen.getByText('Retrieved context')).toBeInTheDocument();
  expect(screen.queryByText('Expected response')).toBeNull();
});

it('leaves an email address alone', async () => {
  const user = userEvent.setup();
  render(<Question />);
  await user.type(field(), 'Did it mail ana@exp');
  expect(screen.queryByText('Expected response')).toBeNull();
});

it('offers no goal for a single turn', async () => {
  const user = userEvent.setup();
  render(<Question />);
  await user.type(field(), '@');
  expect(await screen.findByText('Expected response')).toBeInTheDocument();
  expect(screen.queryByText('Goal')).toBeNull();
});

it('offers a name for plain words, and changes nothing by itself', async () => {
  const user = userEvent.setup();
  const onSaved = jest.fn();
  render(<Question onSaved={onSaved} />);

  await user.type(field(), 'Did it make the expected tool calls?');
  expect(onSaved).toHaveBeenLastCalledWith(
    'Did it make the expected tool calls?'
  );
  await user.click(
    screen.getByRole('button', { name: 'Use Expected tool calls' })
  );
  expect(onSaved).toHaveBeenLastCalledWith(
    'Did it make the {{ expected.tool_calls }}?'
  );
});

it('stops offering once the words are kept', async () => {
  const user = userEvent.setup();
  render(<Question initial="Same as the expected answer?" />);
  await user.click(screen.getByRole('button', { name: 'Keep my words' }));
  expect(
    screen.queryByRole('button', { name: 'Use Expected response' })
  ).toBeNull();
  expect(screen.getByRole('button', { name: /^Type @/ })).toBeInTheDocument();
});

it('says what is wrong with a name it does not know', () => {
  render(<Question initial="Is {{ customer }} happy?" />);
  expect(field()).toBeInvalid();
  expect(field()).toHaveAccessibleDescription(/nothing called “customer”/);
});

it('reads the names in the metric’s other texts too', () => {
  render(
    <QuestionField
      label="Evaluation Prompt"
      value="Is it right?"
      alsoSays={['Compare with {{ expected.response }}', undefined]}
      target="turn"
      onChange={() => {}}
    />
  );
  expect(field()).toHaveAccessibleDescription(
    /Runs only when the test has an expected response/
  );
});

it('has no accessibility violations', async () => {
  const { container } = render(
    <Question initial="Same as {{ expected.response }}?" />
  );
  expect(await axe(container)).toHaveNoViolations();
});

it('reads a saved question', () => {
  const { container } = render(
    <QuestionText text="Same as {{ expected.response }}, {{ other }}?" />
  );
  expect(container).toHaveTextContent(
    'Same as @Expected response, {{ other }}?'
  );
});

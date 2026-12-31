import '@testing-library/jest-dom';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import SortMenu from '../SortMenu';

const OPTIONS = [
  { value: 'name', label: 'Name (A–Z)' },
  { value: 'newest', label: 'Newest first' },
] as const;

it('says the current sort and offers the others', async () => {
  const user = userEvent.setup();
  const onChange = jest.fn();
  render(<SortMenu value="name" options={OPTIONS} onChange={onChange} />);

  await user.click(screen.getByRole('button', { name: 'Sort by: Name (A–Z)' }));
  expect(
    screen.getByRole('menuitemradio', { name: 'Name (A–Z)' })
  ).toBeChecked();
  await user.click(screen.getByRole('menuitemradio', { name: 'Newest first' }));

  expect(onChange).toHaveBeenCalledWith('newest');
});

it('has no accessibility violations when open', async () => {
  const user = userEvent.setup();
  render(<SortMenu value="name" options={OPTIONS} onChange={() => {}} />);
  await user.click(screen.getByRole('button'));
  expect(
    await axe(document.body, { rules: { region: { enabled: false } } })
  ).toHaveNoViolations();
});

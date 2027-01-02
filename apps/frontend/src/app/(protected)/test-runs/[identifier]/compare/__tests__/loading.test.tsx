import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { testRunNameKeys } from '@/constants/query-keys';
import ComparisonLoading from '../loading';

jest.mock('next/navigation', () => ({
  ...jest.requireActual('next/navigation'),
  useParams: () => ({ identifier: 'run-1' }),
}));

const show = (name?: string) => {
  const client = new QueryClient();
  client.setQueryData(testRunNameKeys.detail('run-1'), name);
  return render(
    <QueryClientProvider client={client}>
      <ComparisonLoading />
    </QueryClientProvider>
  );
};

describe('ComparisonLoading', () => {
  it('names the run that was just on screen', async () => {
    const { container } = show('active-mole');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'active-mole compared with'
    );
    expect(screen.getByRole('link', { name: 'active-mole' })).toHaveAttribute(
      'href',
      '/test-runs/run-1'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('greys out the tab names and the columns', () => {
    const { container } = show('active-mole');
    for (const text of ['What changed', 'Run details', 'In failing trials'])
      expect(
        screen.getByText(text).closest('.MuiSkeleton-root')
      ).not.toBeNull();
    expect(container.querySelector('[inert]')).toBeInTheDocument();
  });

  it('waits for the name when the page was opened from a link', () => {
    show();
    expect(
      screen.getByRole('heading', { level: 1, name: 'Loading' })
    ).toBeInTheDocument();
  });
});

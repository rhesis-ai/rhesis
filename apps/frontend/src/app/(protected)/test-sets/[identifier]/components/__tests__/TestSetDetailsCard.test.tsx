import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import type { UUID } from 'crypto';
import type { TestSet } from '@/utils/api-client/interfaces/test-set';
import TestSetDetailsCard from '../TestSetDetailsCard';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: jest.fn() }),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

// The scope allows the edit, so only the test set's own answer can withhold it.
jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  can: jest.requireActual('@/utils/affordances').can,
}));

const testSet: TestSet = {
  id: '00000000-0000-0000-0000-000000000001' as UUID,
  name: 'Plans',
  status: 'active',
  is_published: false,
};

it.each([
  ['offers the edit the server permits', ['test_set:update'], 1],
  ['offers none for a test set kept in a file', ['test_set:delete'], 0],
])('%s', (_name, permitted_actions, count) => {
  render(<TestSetDetailsCard testSet={{ ...testSet, permitted_actions }} />);
  expect(screen.getByText('Plans')).toBeInTheDocument();
  expect(screen.queryAllByRole('button', { name: /edit/i })).toHaveLength(
    count
  );
});

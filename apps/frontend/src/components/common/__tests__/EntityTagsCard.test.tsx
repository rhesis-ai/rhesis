import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import EntityTagsCard from '../EntityTagsCard';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import type { UUID } from 'crypto';

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn(), close: jest.fn() }),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));

const testSet = {
  id: '00000000-0000-0000-0000-000000000001' as UUID,
  tags: [
    { id: '00000000-0000-0000-0000-0000000000a1' as UUID, name: 'safety' },
  ],
};

function renderCard(disabled?: boolean) {
  render(
    <ThemeProvider theme={lightTheme}>
      <EntityTagsCard
        entityType={EntityType.TEST_SET}
        entity={testSet as never}
        disabled={disabled}
      />
    </ThemeProvider>
  );
}

describe('EntityTagsCard', () => {
  it('shows the entity’s tags in an editable field', () => {
    renderCard();
    expect(screen.getByText('safety')).toBeInTheDocument();
    expect(screen.getByLabelText('Tags')).toBeEnabled();
  });

  it('disables the field for people who cannot edit', () => {
    renderCard(true);
    expect(screen.getByLabelText('Tags')).toBeDisabled();
  });
});

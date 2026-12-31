import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import type { RequirementWithMetrics } from '@/utils/api-client/interfaces/requirement';
import RequirementBasicInfo from '../RequirementBasicInfo';

jest.mock('@/components/common/Can', () => ({ useCan: () => true }));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('../../../components/requirement-lookups', () => ({
  useRequirementImpacts: () => ({ data: [] }),
}));
jest.mock('../RequirementSourcesCard', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/common/TagsField', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/requirements/RequirementAutocomplete', () => ({
  __esModule: true,
  default: () => null,
}));

const file = { repo: 'github.com/acme/shop', path: 'refunds.yaml' };

describe('RequirementBasicInfo', () => {
  it.each([
    [undefined, false],
    [file, true],
  ])('leaves the wording to the file %j', async (keptInFile, locked) => {
    const requirement = {
      id: 'r1',
      name: 'Refunds once',
      description: 'Never twice',
      metrics: [],
      kept_in_file: keptInFile,
    } as unknown as RequirementWithMetrics;
    render(
      <RequirementBasicInfo requirement={requirement} onUpdated={jest.fn()} />
    );
    await userEvent.click(screen.getAllByRole('button', { name: /edit/i })[0]);

    for (const text of ['Refunds once', 'Never twice']) {
      const field = screen.getByDisplayValue(text);
      expect((field as HTMLInputElement).disabled).toBe(locked);
    }
  });
});

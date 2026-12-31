import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import RequirementDrawer from '../RequirementDrawer';

jest.mock('@/components/common/Can', () => ({ useCan: () => true }));
jest.mock('../requirement-lookups', () => ({
  useRequirementImpacts: () => ({ data: [] }),
}));
jest.mock('../RequirementOptionsDrawer', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/requirements/RequirementAutocomplete', () => ({
  __esModule: true,
  default: () => null,
}));

const file = { repo: 'github.com/acme/shop', path: 'refunds.yaml' };

describe('RequirementDrawer', () => {
  it.each([
    [undefined, false],
    [file, true],
  ])('leaves the wording to the file %j', (keptInFile, locked) => {
    render(
      <RequirementDrawer
        open
        onClose={jest.fn()}
        onSave={jest.fn()}
        name="Refunds once"
        description="Declines a second refund."
        keptInFile={keptInFile}
      />
    );
    for (const label of [/Name/, /Description/]) {
      const field = screen.getByLabelText(label);
      if (locked) expect(field).toBeDisabled();
      else expect(field).toBeEnabled();
    }
    expect(screen.getByLabelText('Impact')).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(Boolean(screen.queryByText('refunds.yaml'))).toBe(locked);
  });
});

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import type { UUID } from 'crypto';
import { DEFAULT_AUTHENTICATED_PATH, ONBOARDING_PATH } from '@/constants/paths';
import { goToReturnTo } from '@/utils/return-to';
import OnboardingPageClient from '../OnboardingPageClient';

const NEXT_LABEL = 'next';

jest.mock('@/utils/return-to', () => ({
  ...jest.requireActual('@/utils/return-to'),
  goToReturnTo: jest.fn(),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: null,
    status: 'authenticated',
    update: jest.fn().mockResolvedValue(null),
  }),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/utils/active-project', () => ({
  writeActiveProjectId: jest.fn(),
}));

jest.mock('@/hooks/useEndpoints', () => ({
  useCreateProject: () =>
    jest.fn().mockResolvedValue({ id: 'project-1', name: 'Agents' }),
}));

jest.mock('@/hooks/useUsers', () => ({
  useCreateUser: () => jest.fn(),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getOrganizationsClient: () => ({
      createOrganization: jest.fn().mockResolvedValue({ id: 'org-1' }),
      loadInitialData: jest.fn().mockResolvedValue({ status: 'success' }),
    }),
    getUsersClient: () => ({
      updateUser: jest.fn().mockResolvedValue({ session_token: 'new-token' }),
      updateUserSettings: jest.fn().mockResolvedValue({}),
    }),
  })),
}));

// The real steps are forms; only the step transitions matter here.
jest.mock('../OnboardingShell', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

function StepStub({ onNext }: { onNext: () => void }) {
  return (
    <button type="button" onClick={onNext}>
      {NEXT_LABEL}
    </button>
  );
}

jest.mock('../OrganizationDetailsStep', () => ({
  __esModule: true,
  default: (props: { onNext: () => void }) => <StepStub {...props} />,
}));
jest.mock('../InviteTeamStep', () => ({
  __esModule: true,
  default: (props: { onNext: () => void }) => <StepStub {...props} />,
}));
jest.mock('../FinishStep', () => ({
  __esModule: true,
  default: (props: { onNext: () => void }) => <StepStub {...props} />,
}));

const mockGoToReturnTo = goToReturnTo as jest.Mock;
const { safeReturnTo } = jest.requireActual('@/utils/return-to');

async function completeOnboarding(search: string) {
  window.history.replaceState({}, '', `${ONBOARDING_PATH}${search}`);
  render(<OnboardingPageClient userId={'user-1' as UUID} />);

  for (let step = 0; step < 3; step++) {
    fireEvent.click(screen.getByRole('button', { name: NEXT_LABEL }));
  }

  await waitFor(() => expect(mockGoToReturnTo).toHaveBeenCalledTimes(1), {
    timeout: 3000,
  });
  // Where the real helper would send the browser.
  return safeReturnTo(mockGoToReturnTo.mock.calls[0][0]);
}

describe('OnboardingPageClient completion', () => {
  beforeEach(() => {
    mockGoToReturnTo.mockClear();
  });

  it('goes to the return_to target, such as the OAuth consent page', async () => {
    const consent =
      '/oauth/authorize?client_id=https%3A%2F%2Fapp.example%2Fc.json&state=a%26b';
    const query = new URLSearchParams({ return_to: consent });

    expect(await completeOnboarding(`?${query}`)).toBe(consent);
  });

  it('goes to the default page without a return_to', async () => {
    expect(await completeOnboarding('')).toBe(DEFAULT_AUTHENTICATED_PATH);
  });

  it.each([
    '//evil.com',
    'https://evil.com',
    '/\\evil.com',
    'javascript:alert(1)',
  ])('drops unsafe return_to %s', async unsafe => {
    const query = new URLSearchParams({ return_to: unsafe });

    expect(await completeOnboarding(`?${query}`)).toBe(
      DEFAULT_AUTHENTICATED_PATH
    );
  });
});

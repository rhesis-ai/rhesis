/**
 * The cross-request lookup cache must never answer one user with another
 * user's data: same organisation, same project, same lookup version.
 */
import type { ServerIdentity } from '@/utils/api-client/server-factory';
import { getServerFeatures, getServerPermissions } from '../server-permissions';
import { clearServerRequestCache } from '../server-request-cache';

let currentIdentity: ServerIdentity | null = null;
const mockGetFeatures = jest.fn();
const mockGetMyPermissions = jest.fn();

// `React.cache` only dedupes inside a server render; pass the function through.
jest.mock('react', () => ({
  ...jest.requireActual('react'),
  cache: (fn: unknown) => fn,
}));

// Like the real factory, each one carries the token of the render that made it.
jest.mock('@/utils/api-client/server-factory', () => ({
  createServerApiFactory: async () => {
    const caller = currentIdentity?.userId;
    return {
      getFeaturesClient: () => ({ getFeatures: () => mockGetFeatures(caller) }),
      getPermissionsClient: () => ({
        getMyPermissions: () => mockGetMyPermissions(caller),
      }),
    };
  },
  getServerIdentity: async () => currentIdentity,
}));

let currentProject: string | undefined = '6f538f5c-8c9c-4331-a7a9-303a62ddc760';

jest.mock('@/utils/server-active-project', () => ({
  getServerActiveProjectId: async () => currentProject,
}));

const as = (userId: string): ServerIdentity => ({
  userId,
  organizationId: 'org-1',
  lookupVersion: '',
});

// Each load answers for the token it was sent with, as the backend does.
const answerAsCaller = () => {
  mockGetFeatures.mockImplementation(async (caller: string) => ({
    enabled: [],
    owner: caller,
  }));
  mockGetMyPermissions.mockImplementation(async (caller: string) => [
    `owner:${caller}`,
  ]);
};

describe('lookup cache isolation', () => {
  beforeEach(() => {
    clearServerRequestCache();
    mockGetFeatures.mockReset();
    mockGetMyPermissions.mockReset();
    answerAsCaller();
  });

  it('never gives one user the permissions cached for another', async () => {
    currentIdentity = as('alice');
    expect(await getServerPermissions()).toEqual(['owner:alice']);

    currentIdentity = as('bob');
    expect(await getServerPermissions()).toEqual(['owner:bob']);

    currentIdentity = as('alice');
    expect(await getServerPermissions()).toEqual(['owner:alice']);
    expect(mockGetMyPermissions).toHaveBeenCalledTimes(2);
  });

  it('never gives one user the features cached for another', async () => {
    currentIdentity = as('alice');
    expect(await getServerFeatures()).toMatchObject({ owner: 'alice' });

    currentIdentity = as('bob');
    expect(await getServerFeatures()).toMatchObject({ owner: 'bob' });
    expect(mockGetFeatures).toHaveBeenCalledTimes(2);
  });

  it('keeps concurrent first loads for two users apart', async () => {
    currentIdentity = as('alice');
    const alice = getServerPermissions();
    currentIdentity = as('bob');
    const bob = getServerPermissions();

    expect(await alice).toEqual(['owner:alice']);
    expect(await bob).toEqual(['owner:bob']);
  });

  it('does not cache permissions under a project id that is not a UUID', async () => {
    currentIdentity = as('alice');
    currentProject = 'x'.repeat(4000);
    try {
      await getServerPermissions();
      await getServerPermissions();
    } finally {
      currentProject = '6f538f5c-8c9c-4331-a7a9-303a62ddc760';
    }

    expect(mockGetMyPermissions).toHaveBeenCalledTimes(2);
  });

  it('does not cache anything for a caller without an identity', async () => {
    currentIdentity = null;
    await getServerPermissions();
    await getServerPermissions();

    expect(mockGetMyPermissions).toHaveBeenCalledTimes(2);
  });
});

/** @jest-environment node */
jest.mock('next-auth', () => ({ __esModule: true, default: () => ({}) }));
jest.mock('next-auth/jwt', () => ({
  getToken: jest.fn(),
  encode: ({ token }: { token: unknown }) => JSON.stringify(token),
}));
jest.mock('next-auth/providers/credentials', () => ({
  __esModule: true,
  default: () => ({}),
}));

const jwtFor = (user: Record<string, unknown>) =>
  `h.${Buffer.from(JSON.stringify({ exp: 9999999999, user })).toString('base64url')}.s`;

type JwtCallback = (args: unknown) => Promise<{
  user: Record<string, unknown>;
}>;

describe('the session copy of the user', () => {
  let jwt: JwtCallback;

  beforeAll(async () => {
    process.env.NEXTAUTH_SECRET = 'test-secret';
    const { authConfig } = await import('@/auth');
    jwt = authConfig.callbacks?.jwt as unknown as JwtCallback;
  });

  it('picks up a verified email from the token onboarding returns', async () => {
    const stale = {
      id: 'u1',
      email: 'new@example.com',
      is_email_verified: false,
      email_verification_due_at: '2027-01-03T00:00:00Z',
    };

    const token = await jwt({
      token: { user: stale, session_token: jwtFor(stale), refresh_token: 'r' },
      trigger: 'update',
      session: {
        session_token: jwtFor({
          ...stale,
          is_email_verified: true,
          organization_id: 'org-1',
        }),
      },
    });

    expect(token.user).toMatchObject({
      is_email_verified: true,
      organization_id: 'org-1',
    });
  });

  it('picks it up when an expired token is refreshed', async () => {
    const stale = { id: 'u1', is_email_verified: false };
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () =>
        Promise.resolve({
          access_token: jwtFor({ ...stale, is_email_verified: true }),
          refresh_token: 'r',
        }),
    });

    const token = await jwt({
      token: {
        user: stale,
        session_token: jwtFor(stale),
        refresh_token: 'r',
        access_token_expires: 0,
      },
    });

    expect(token.user.is_email_verified).toBe(true);
  });

  it('writes it to the cookie when the proxy refreshes the token', async () => {
    const stale = { id: 'u1', is_email_verified: false };
    const { getToken } = await import('next-auth/jwt');
    (getToken as jest.Mock).mockResolvedValue({
      user: stale,
      session_token: jwtFor(stale),
      refresh_token: 'proxy-refresh',
      access_token_expires: 0,
    });
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () =>
        Promise.resolve({
          access_token: jwtFor({ ...stale, is_email_verified: true }),
          refresh_token: 'proxy-refresh',
        }),
    });
    const { getFreshAccessToken } = await import('@/auth');

    const { refreshedCookie } = await getFreshAccessToken({ headers: {} });

    expect(JSON.parse(refreshedCookie ?? '{}').user.is_email_verified).toBe(
      true
    );
  });
});

/**
 * @jest-environment node
 */
import { NextRequest } from 'next/server';
import { GET } from '../route';

const fetchMock = jest.fn();

beforeEach(() => {
  fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));
  global.fetch = fetchMock;
});

afterEach(() => jest.clearAllMocks());

async function cookieSentFor(cookie?: string): Promise<string | undefined> {
  await GET(
    new NextRequest('http://localhost:3000/api/auth-config', {
      headers: cookie ? { cookie } : {},
    })
  );
  return fetchMock.mock.calls[0][1].headers.cookie;
}

describe('GET /api/auth-config', () => {
  it('passes on the organization of the last SSO sign-in, and no other cookie', async () => {
    expect(
      await cookieSentFor('next-auth.session-token=x; rhesis-sso-org=acme')
    ).toBe('rhesis-sso-org=acme');
  });

  it('sends no cookie without one', async () => {
    expect(await cookieSentFor('next-auth.session-token=x')).toBeUndefined();
  });
});

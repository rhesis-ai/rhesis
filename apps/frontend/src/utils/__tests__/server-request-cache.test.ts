/**
 * @jest-environment node
 *
 * `server-request-cache` imports `next/server` types and is used from route
 * handlers, so it runs in the node environment like the proxy tests.
 */
import { NextRequest } from 'next/server';
import { proxyToBackend } from '../backend-proxy';
import {
  LOOKUP_VERSION_COOKIE,
  cachedAcrossRequests,
  clearServerRequestCache,
  isCacheableProjectId,
  parseLookupVersion,
  userKey,
  writeChangesLookups,
} from '../server-request-cache';

describe('cachedAcrossRequests', () => {
  beforeEach(() => {
    clearServerRequestCache();
    jest.useRealTimers();
  });

  it('answers repeat lookups from the cache', async () => {
    const load = jest.fn().mockResolvedValue('value');

    await cachedAcrossRequests('k', 1000, load);
    const second = await cachedAcrossRequests('k', 1000, load);

    expect(second).toBe('value');
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('shares one pending load between concurrent callers', async () => {
    const load = jest.fn().mockResolvedValue('value');

    await Promise.all([
      cachedAcrossRequests('k', 1000, load),
      cachedAcrossRequests('k', 1000, load),
    ]);

    expect(load).toHaveBeenCalledTimes(1);
  });

  it('asks again once the entry has expired', async () => {
    jest.useFakeTimers();
    const load = jest.fn().mockResolvedValue('value');

    await cachedAcrossRequests('k', 1000, load);
    jest.advanceTimersByTime(1001);
    await cachedAcrossRequests('k', 1000, load);

    expect(load).toHaveBeenCalledTimes(2);
  });

  it('does not keep a failure', async () => {
    const load = jest
      .fn()
      .mockRejectedValueOnce(new Error('backend down'))
      .mockResolvedValue('value');

    await expect(cachedAcrossRequests('k', 1000, load)).rejects.toThrow();
    await expect(cachedAcrossRequests('k', 1000, load)).resolves.toBe('value');
  });

  it('does not keep an answer the caller rejects', async () => {
    const load = jest.fn().mockResolvedValue({ accepted: false });
    const keep = (value: { accepted: boolean }) => value.accepted;

    await cachedAcrossRequests('k', 1000, load, keep);
    await cachedAcrossRequests('k', 1000, load, keep);

    expect(load).toHaveBeenCalledTimes(2);
  });

  it('keys each user and lookup version apart', () => {
    const base = { organizationId: 'o', userId: 'u', lookupVersion: '' };

    expect(userKey(base)).not.toBe(userKey({ ...base, userId: 'v' }));
    expect(userKey(base)).not.toBe(userKey({ ...base, lookupVersion: '1' }));
  });
});

describe('browser-supplied key parts', () => {
  it('keeps a version the BFF wrote', () => {
    expect(parseLookupVersion('1764531200000')).toBe('1764531200000');
  });

  it.each([undefined, '', 'abc', '1'.repeat(17), '12;drop', 'x'.repeat(4000)])(
    'drops a version it did not write (%s)',
    raw => {
      expect(parseLookupVersion(raw)).toBe('');
    }
  );

  it('caches only under UUID project ids', () => {
    expect(isCacheableProjectId(undefined)).toBe(true);
    expect(isCacheableProjectId('6f538f5c-8c9c-4331-a7a9-303a62ddc760')).toBe(
      true
    );
    expect(isCacheableProjectId('project-1')).toBe(false);
    expect(isCacheableProjectId('x'.repeat(4000))).toBe(false);
  });
});

describe('writeChangesLookups', () => {
  it.each([
    ['POST', '/projects/'],
    ['POST', '/projects/p1/members'],
    ['DELETE', '/projects/p1/members/u1'],
    ['PATCH', '/users/settings'],
    ['PUT', '/users/u1'],
    ['POST', '/organizations/o1/load-initial-data'],
    ['POST', '/models/'],
    ['PUT', '/platform/rhesis-key'],
  ])('%s %s moves the lookup version', (method, path) => {
    expect(writeChangesLookups(method, path)).toBe(true);
  });

  it.each([
    ['GET', '/projects/mine'],
    ['GET', '/users/settings'],
    ['POST', '/test_runs/'],
    ['POST', '/projectsx'],
  ])('%s %s leaves it alone', (method, path) => {
    expect(writeChangesLookups(method, path)).toBe(false);
  });
});

describe('proxyToBackend lookup version', () => {
  const fetchMock = jest.fn();
  const originalFetch = global.fetch;

  beforeEach(() => {
    fetchMock.mockReset();
    global.fetch = fetchMock as unknown as typeof fetch;
  });

  afterAll(() => {
    global.fetch = originalFetch;
  });

  const send = (method: string, path: string) =>
    proxyToBackend(
      new NextRequest(`https://app.example.com/api/backend${path}`, {
        method,
        body: method === 'GET' ? undefined : '{}',
      }),
      { backendPath: path }
    );

  it('stamps the browser after a write that changes a lookup', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));

    const res = await send('POST', '/projects/');

    expect(res.cookies.get(LOOKUP_VERSION_COOKIE)?.value).toMatch(/^\d+$/);
  });

  it('leaves the browser alone when the write fails', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 422 }));

    const res = await send('POST', '/projects/');

    expect(res.cookies.get(LOOKUP_VERSION_COOKIE)).toBeUndefined();
  });

  it('leaves the browser alone on a read', async () => {
    fetchMock.mockResolvedValue(new Response('[]', { status: 200 }));

    const res = await send('GET', '/projects/mine');

    expect(res.cookies.get(LOOKUP_VERSION_COOKIE)).toBeUndefined();
  });
});

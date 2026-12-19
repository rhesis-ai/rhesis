import { MetricTuningClient } from '../metric-tuning-client';
import { UUID } from 'crypto';

const BASE_URL = 'http://localhost/api/backend';
const METRIC_ID = 'm1m1m1m1-0000-0000-0000-000000000001' as UUID;
const TEST_ID = 't1t1t1t1-0000-0000-0000-000000000001' as UUID;

function makeFetch(body: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? 'OK' : 'Error',
    headers: {
      get: () => null,
      entries: () => [],
    },
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as unknown as Response);
}

describe('MetricTuningClient', () => {
  let client: MetricTuningClient;
  let fetchMock: jest.Mock;

  beforeEach(() => {
    client = new MetricTuningClient('test-token');
    fetchMock = jest.fn();
    global.fetch = fetchMock;
  });

  afterEach(() => jest.restoreAllMocks());

  it('lists tuning cases for a metric', async () => {
    fetchMock.mockResolvedValue(makeFetch([{ id: TEST_ID, input: 'hi' }]));

    const result = await client.getTuningCases(METRIC_ID);

    expect(fetchMock).toHaveBeenCalledWith(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/cases`,
      expect.objectContaining({ cache: 'no-store' })
    );
    expect(result).toHaveLength(1);
  });

  it('creates a tuning case', async () => {
    fetchMock.mockResolvedValue(makeFetch({ id: TEST_ID }));

    await client.createTuningCase(METRIC_ID, {
      turns: [{ input: 'How are you?', reply: 'Fine.' }],
      reference_answer: 'A polite reply.',
    });

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE_URL}/metrics/${METRIC_ID}/tuning/cases`);
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({
      turns: [{ input: 'How are you?', reply: 'Fine.' }],
      reference_answer: 'A polite reply.',
    });
  });

  it('sends only the fields given on update', async () => {
    fetchMock.mockResolvedValue(makeFetch({ id: TEST_ID }));

    await client.updateTuningCase(METRIC_ID, TEST_ID, { goal: 'Be polite' });

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/cases/${TEST_ID}`
    );
    expect(options.method).toBe('PUT');
    expect(JSON.parse(options.body)).toEqual({ goal: 'Be polite' });
  });

  it('records an accept without a comment', async () => {
    fetchMock.mockResolvedValue(makeFetch({ id: TEST_ID }));

    await client.annotateTuningCase(METRIC_ID, TEST_ID, {
      decision: 'accepted',
    });

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/cases/${TEST_ID}/annotate`
    );
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({ decision: 'accepted' });
  });

  it("records a rejection with the reviewer's comment", async () => {
    fetchMock.mockResolvedValue(makeFetch({ id: TEST_ID }));

    await client.annotateTuningCase(METRIC_ID, TEST_ID, {
      decision: 'rejected',
      comment: 'Far too lenient.',
    });

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/cases/${TEST_ID}/annotate`
    );
    expect(JSON.parse(options.body)).toEqual({
      decision: 'rejected',
      comment: 'Far too lenient.',
    });
  });

  it('accepts every case still unreviewed and returns the list', async () => {
    fetchMock.mockResolvedValue(
      makeFetch([{ id: TEST_ID, outcome: 'accepted' }])
    );

    const result = await client.acceptRemainingTuningCases(METRIC_ID);

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/annotations/accept-rest`
    );
    expect(options.method).toBe('POST');
    expect(result).toHaveLength(1);
  });

  it('asks for an improvement with no body at all', async () => {
    fetchMock.mockResolvedValue(
      makeFetch({ improvement: {}, changed: [], rejections_used: 2 })
    );

    const result = await client.improveFromAnnotations(METRIC_ID);

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE_URL}/metrics/${METRIC_ID}/tuning/improve`);
    expect(options.method).toBe('POST');
    // The rejections are read server-side; there is nothing for a caller to send.
    expect(options.body).toBeUndefined();
    expect(result.rejections_used).toBe(2);
  });

  it('asks for the run-sourced rejections to be left out', async () => {
    fetchMock.mockResolvedValue(
      makeFetch({ improvement: {}, changed: [], rejections_used: 1 })
    );

    await client.improveFromAnnotations(METRIC_ID, {
      includeRunAnnotations: false,
    });

    const [url] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/improve?include_run_annotations=false`
    );
  });

  it('sends no flag when the run-sourced rejections are wanted', async () => {
    // The server defaults it on, so spelling the default into every request
    // would make a later change to that default a two-sided edit.
    fetchMock.mockResolvedValue(
      makeFetch({ improvement: {}, changed: [], rejections_used: 1 })
    );

    await client.improveFromAnnotations(METRIC_ID, {
      includeRunAnnotations: true,
    });

    const [url] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE_URL}/metrics/${METRIC_ID}/tuning/improve`);
  });

  it('deletes a tuning case', async () => {
    fetchMock.mockResolvedValue(makeFetch({ deleted: true, case_id: TEST_ID }));

    const result = await client.deleteTuningCase(METRIC_ID, TEST_ID);

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(
      `${BASE_URL}/metrics/${METRIC_ID}/tuning/cases/${TEST_ID}`
    );
    expect(options.method).toBe('DELETE');
    expect(result.deleted).toBe(true);
  });
});

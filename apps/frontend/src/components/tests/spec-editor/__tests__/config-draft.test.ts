import shapes from '../../../../../../../tests/fixtures/test_shapes.json';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import {
  cleanSpec,
  pinnedPlace,
  replyTarget,
  specProblems,
} from '@/utils/test-spec';
import {
  addTurn,
  configDraft,
  draftKey,
  parsedParameters,
  removeTurn,
  setMessage,
  specOfDraft,
  toggleHistory,
} from '../config-draft';

const SHAPES = shapes as unknown as Record<string, TestSpec>;

describe('config draft', () => {
  it.each(Object.keys(SHAPES))('saves the %s shape unchanged', name => {
    const spec = SHAPES[name];
    expect(cleanSpec(specOfDraft(configDraft(spec, [], null)))).toEqual(
      cleanSpec(spec)
    );
  });

  it('moves expectations and reply pins with their message when one is removed', () => {
    const spec: TestSpec = {
      messages: [
        { role: 'user', content: 'A' },
        { role: 'user', content: 'B' },
        { role: 'user', content: 'C' },
      ],
      expect: { replies: [{}, { response: 'b' }, { response: 'c' }] },
      metrics: [
        { id: 'm1', name: 'On B', class_name: 'X', target: replyTarget(1) },
        { id: 'm2', name: 'On C', class_name: 'X', target: replyTarget(2) },
      ],
    };
    const next = specOfDraft(removeTurn(configDraft(spec, [], null), 1));
    expect(next.messages.map(m => m.content)).toEqual(['A', 'C']);
    expect(next.expect.replies).toEqual([{}, { response: 'c' }]);
    expect(next.metrics.map(m => [m.id, pinnedPlace(m)])).toEqual([['m2', 1]]);
  });

  it('saves the expected context of each reply, without empty ones', () => {
    const spec: TestSpec = {
      messages: [
        { role: 'user', content: 'A' },
        { role: 'user', content: 'B' },
      ],
      expect: { replies: [{}, { context: ['Refund policy', ' '] }] },
      metrics: [],
    };
    const draft = configDraft(spec, [], null);
    expect(cleanSpec(specOfDraft(draft)).expect.replies).toEqual([
      {},
      { context: ['Refund policy'] },
    ]);
    // An empty field someone just added is no change to save.
    expect(
      draftKey(setMessage(draft, draft.messages[0].key, { context: [''] }))
    ).toBe(draftKey(draft));
  });

  it('removes a turn together with its history reply', () => {
    const draft = configDraft(SHAPES.given_history, [], null);
    const next = specOfDraft(removeTurn(draft, 0));
    expect(next.messages.map(m => m.role)).toEqual([
      'user',
      'assistant',
      'user',
    ]);
  });

  it('turns a turn into history and back, taking its text along', () => {
    const start = configDraft(SHAPES.one_message, [], null);
    const history = toggleHistory(addTurn(start), 0);
    expect(specOfDraft(history).messages.map(m => m.role)).toEqual([
      'user',
      'assistant',
      'user',
    ]);
    expect(history.messages[1].message.content).toBe('Paris');
    const back = toggleHistory(history, 0);
    expect(specOfDraft(back).messages.map(m => m.role)).toEqual([
      'user',
      'user',
    ]);
    expect(back.messages[0].response).toBe('Paris');
  });

  it('expects nothing of history, whatever the turn expected before', () => {
    const draft = configDraft(
      {
        messages: [
          { role: 'user', content: 'A' },
          { role: 'user', content: 'B' },
        ],
        expect: { replies: [{ response: 'a', context: ['Policy'] }] },
        metrics: [],
      },
      [],
      null
    );
    const spec = specOfDraft(toggleHistory(draft, 0));
    expect(spec.expect.replies).toEqual([{}, {}]);
    expect(specProblems(spec)).toEqual([]);
  });

  it('counts attached metrics and parameters as changes', () => {
    const draft = configDraft(SHAPES.one_message, ['a'], { tier: 'gold' });
    expect(draftKey({ ...draft, attachedIds: ['a'] })).toBe(draftKey(draft));
    expect(draftKey({ ...draft, attachedIds: [] })).not.toBe(draftKey(draft));
    expect(draftKey({ ...draft, parameters: '{}' })).not.toBe(draftKey(draft));
  });

  it('reads parameters as an object, none, or not valid', () => {
    expect(parsedParameters('')).toBeNull();
    expect(parsedParameters('{}')).toBeNull();
    expect(parsedParameters('{"a": 1}')).toEqual({ a: 1 });
    expect(parsedParameters('[1]')).toBeUndefined();
    expect(parsedParameters('{')).toBeUndefined();
  });
});

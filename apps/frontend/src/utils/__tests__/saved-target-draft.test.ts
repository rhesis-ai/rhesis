import type { UUID } from 'crypto';
import type { MetricTargetChoice } from '@/utils/api-client/interfaces/metric';
import {
  definitionKey,
  draftFromTarget,
  followSavedTarget,
  savedTargetConfig,
  targetDefinition,
} from '@/utils/metric-target-draft';

const CHOICES: MetricTargetChoice[] = [
  { on: 'turn', label: 'Each turn', description: '', per_span: false },
  {
    on: 'conversation',
    label: 'The conversation',
    description: '',
    per_span: false,
  },
  {
    on: 'tool_call',
    label: 'Each tool call',
    description: '',
    per_span: true,
    span_kind: 'tool.invoke',
  },
];
const REFUND = {
  on: 'tool_call',
  name: 'issue_refund',
  within: 'billing_agent',
};
const SAVED = { id: 's-1' as UUID, name: 'Refund tool calls', target: REFUND };

describe('saved targets in the target draft', () => {
  it('follows a saved target and keeps the pass rule', () => {
    const draft = {
      ...draftFromTarget(
        { on: 'turn', aggregate: 'share', min_share: 0.9 },
        'turn'
      ),
    };
    const next = followSavedTarget(draft, SAVED, CHOICES);
    expect(next.on).toBe('tool_call');
    expect(next.name).toBe('issue_refund');
    expect(next.within).toBe('billing_agent');
    expect(next.aggregate).toBe('share');
    expect(next.minSharePercent).toBe('90');
    expect(next.savedTarget).toEqual({ id: 's-1', name: 'Refund tool calls' });
  });

  it('drops the pass rule when the saved kind is judged once', () => {
    const draft = draftFromTarget({ on: 'turn', aggregate: 'any' }, 'turn');
    const next = followSavedTarget(
      draft,
      { ...SAVED, target: { on: 'conversation' } },
      CHOICES
    );
    expect(next.aggregate).toBe('all');
  });

  it('sends the saved target, null to detach, nothing otherwise', () => {
    const following = draftFromTarget(REFUND, 'turn', null, {
      id: 's-1' as UUID,
      name: 'x',
    });
    const own = draftFromTarget(REFUND, 'turn');
    expect(savedTargetConfig(following, false)).toEqual({
      saved_target_id: 's-1',
    });
    expect(savedTargetConfig(own, true)).toEqual({ saved_target_id: null });
    expect(savedTargetConfig(own, false)).toEqual({});
  });

  it('compares targets without their pass rule', () => {
    expect(targetDefinition({ ...REFUND, aggregate: 'any' })).toEqual(REFUND);
    expect(
      definitionKey({ ...REFUND, aggregate: 'share', min_share: 0.5 })
    ).toBe(definitionKey(REFUND));
  });
});

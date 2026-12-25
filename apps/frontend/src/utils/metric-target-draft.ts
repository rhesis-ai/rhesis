import type {
  ConditionOperatorChoice,
  ConditionValueType,
  MetricTarget,
  MetricTargetAggregate,
  MetricTargetAttributeValue,
  MetricTargetChoice,
  MetricTargetCondition,
  SpecialFieldChoice,
} from '@/utils/api-client/interfaces/metric';
import type {
  SpanAttributeCatalogue,
  SpanAttributeSummary,
} from '@/utils/api-client/interfaces/telemetry';
import type { SavedTargetReference } from '@/utils/api-client/interfaces/saved-target';
import {
  CONDITION_OP,
  METRIC_TARGET,
  SPECIAL_FIELD,
  targetConditions,
} from '@/utils/metric-targets';

/**
 * The target builder's working copy. Text fields hold what was typed, so a
 * half-written condition survives until it is complete; `targetFromDraft`
 * turns it into the target the API stores.
 */

/** What an operator compares with, mirroring the SDK's `ValueType`. */
export const VALUE_TYPE = {
  NONE: 'none',
  NUMBER: 'number',
  LIST: 'list',
  TEXT: 'text',
  PATTERN: 'pattern',
} as const satisfies Record<string, ConditionValueType>;

/** How several units' verdicts make the metric's: the SDK's `Aggregation`. */
export const TARGET_AGGREGATE = {
  ALL: 'all',
  ANY: 'any',
  SHARE: 'share',
} as const satisfies Record<string, MetricTargetAggregate>;

/** Default share of units that must pass, in percent, when "at least" is picked. */
export const DEFAULT_MIN_SHARE_PERCENT = '90';

/** Words for the operators the API sends; an unknown one shows as itself. */
const OPERATOR_LABELS: Record<string, string> = {
  '==': 'is',
  '!=': 'is not',
  '<': 'is under',
  '<=': 'is at most',
  '>': 'is over',
  '>=': 'is at least',
  in: 'is any of',
  not_in: 'is none of',
  contains: 'contains',
  matches: 'matches pattern',
  exists: 'is set',
  not_exists: 'is not set',
};

export function operatorLabel(op: string): string {
  return OPERATOR_LABELS[op] ?? op;
}

type StoredValue = MetricTargetCondition['value'];

export interface ConditionDraft {
  /** Stable React key; never sent. */
  id: string;
  field: string;
  op: string;
  /** Text for one value, a list for `in`/`not_in`. */
  value: string | string[];
  /** The stored value, so an untouched 200 or true goes back as a number or boolean. */
  stored?: StoredValue;
}

export interface TargetDraft {
  on: string;
  /** Per-span presets only: the first name "Which one?" holds. */
  name: string;
  /** Its other names; with any, the target picks them with a `name in` condition. */
  moreNames?: string[];
  /** Per-span presets and custom spans. */
  within: string;
  conditions: ConditionDraft[];
  readInput: string;
  readOutput: string;
  aggregate: MetricTargetAggregate;
  /** Percent, as typed; only read with aggregate `share`. */
  minSharePercent: string;
  /** The stored share, sent unrounded while the shown percent is untouched. */
  storedMinShare?: number;
  /** The description the target was read from, kept as a note; never part of the target. */
  note?: string;
  /**
   * The saved target the metric follows. Its conditions are then the saved
   * ones, read-only here; the pass rule stays the metric's own.
   */
  savedTarget?: SavedTargetReference | null;
}

let nextConditionId = 0;
function conditionId(): string {
  nextConditionId += 1;
  return `condition-${nextConditionId}`;
}

export function emptyCondition(op = ''): ConditionDraft {
  return { id: conditionId(), field: '', op, value: '' };
}

function valueText(value: MetricTargetAttributeValue): string {
  return String(value);
}

/** A stored condition as an editable row. */
export function conditionDraft(
  condition: MetricTargetCondition
): ConditionDraft {
  const { value } = condition;
  return {
    id: conditionId(),
    field: condition.field,
    op: condition.op,
    value: Array.isArray(value)
      ? value.map(valueText)
      : value === undefined || value === null
        ? ''
        : valueText(value),
    stored: value,
  };
}

/** A share as the percent the field shows: 0.9 is "90", 0.12345 is "12.3". */
function sharePercentText(share: number): string {
  return String(Math.round(share * 1000) / 10);
}

/** The names a draft's "Which one?" holds. */
export function draftNames(draft: TargetDraft): string[] {
  return [draft.name, ...(draft.moreNames ?? [])].filter(n => n.trim());
}

/** The draft's names set to `names`: the first as `name`, the rest beside it. */
export function withNames(
  names: string[]
): Pick<TargetDraft, 'name' | 'moreNames'> {
  const kept = names.map(n => n.trim()).filter(Boolean);
  return { name: kept[0] ?? '', moreNames: kept.slice(1) };
}

const STEP_PRESETS: string[] = [
  METRIC_TARGET.TOOL_CALL,
  METRIC_TARGET.RETRIEVAL,
  METRIC_TARGET.MODEL_CALL,
  METRIC_TARGET.AGENT,
  METRIC_TARGET.GUARDRAIL,
  METRIC_TARGET.EFFECT,
];

/** A step preset's `name in [...]` condition, which "Which one?" shows as its names. */
function nameChoice(
  target: MetricTarget | null | undefined
): MetricTargetCondition | undefined {
  if (!target || target.name || !STEP_PRESETS.includes(target.on))
    return undefined;
  return targetConditions(target).find(
    c =>
      c.field === SPECIAL_FIELD.NAME &&
      c.op === NAME_IN_OP &&
      Array.isArray(c.value) &&
      c.value.length > 0 &&
      c.value.every(v => typeof v === 'string')
  );
}

/** The operator a preset's several names are stored with. */
const NAME_IN_OP = 'in';

/** The draft for a stored target, or for a new one judging `defaultOn`. */
export function draftFromTarget(
  target: MetricTarget | null | undefined,
  defaultOn: string,
  note?: string | null,
  savedTarget?: SavedTargetReference | null
): TargetDraft {
  const share = target?.min_share;
  const names = nameChoice(target);
  return {
    on: target?.on ?? defaultOn,
    ...(names
      ? withNames((names.value as string[]).map(String))
      : { name: target?.name ?? '', moreNames: [] }),
    within: target?.within ?? '',
    conditions: targetConditions(target)
      .filter(c => c !== names)
      .map(conditionDraft),
    readInput: target?.read?.input ?? '',
    readOutput: target?.read?.output ?? '',
    aggregate: target?.aggregate ?? TARGET_AGGREGATE.ALL,
    minSharePercent:
      share === undefined ? DEFAULT_MIN_SHARE_PERCENT : sharePercentText(share),
    storedMinShare: share,
    note: note ?? '',
    savedTarget: savedTarget ?? null,
  };
}

/**
 * The draft following `saved`: its definition, with the draft's pass rule kept
 * when both kinds take one. The conditions are read-only while it follows.
 */
export function followSavedTarget(
  draft: TargetDraft,
  saved: SavedTargetReference & { target: MetricTarget },
  choices: ChoiceShape[]
): TargetDraft {
  const next = draftFromTarget(saved.target, draft.on, '', {
    id: saved.id,
    name: saved.name,
  });
  if (
    !isPerUnitTarget(next.on, choices) ||
    !isPerUnitTarget(draft.on, choices)
  ) {
    return next;
  }
  return {
    ...next,
    aggregate: draft.aggregate,
    minSharePercent: draft.minSharePercent,
    storedMinShare: draft.storedMinShare,
  };
}

/** The saved target to send with a metric write: its id, or null to detach. */
export function savedTargetConfig(
  draft: TargetDraft,
  hadSavedTarget: boolean
): { saved_target_id?: SavedTargetReference['id'] | null } {
  if (draft.savedTarget) return { saved_target_id: draft.savedTarget.id };
  return hadSavedTarget ? { saved_target_id: null } : {};
}

/** The note to store with the target, when there is one; null when it was
 *  cleared, so a stored note goes too. */
export function targetNoteConfig(
  draft: TargetDraft,
  hadNote = false
): { target_note?: string | null } {
  const note = draft.note?.trim() ?? '';
  if (note) return { target_note: note };
  return hadNote ? { target_note: null } : {};
}

type ChoiceShape = Pick<MetricTargetChoice, 'on' | 'per_span' | 'span_kind'>;

/** Judges spans one by one: a per-span preset, or custom spans. */
export function isPerSpanTarget(on: string, choices: ChoiceShape[]): boolean {
  return (
    on === METRIC_TARGET.SPAN ||
    (choices.find(c => c.on === on)?.per_span ?? false)
  );
}

/**
 * Has several units, so it takes conditions, `read` and a pass rule: per-span
 * targets and each turn. The conversation and the whole run are one unit.
 */
export function isPerUnitTarget(on: string, choices: ChoiceShape[]): boolean {
  return on === METRIC_TARGET.REPLY || isPerSpanTarget(on, choices);
}

/** The operator a new row starts with: `==` when the API offers it, else its first. */
export function defaultOperator(operators: ConditionOperatorChoice[]): string {
  return findOperator(CONDITION_OP.EQ, operators)?.op ?? operators[0]?.op ?? '';
}

export function findOperator(
  op: string,
  operators: ConditionOperatorChoice[]
): ConditionOperatorChoice | undefined {
  return operators.find(o => o.op === op);
}

/** A number typed as text, or null when it isn't one. */
function parsedNumber(text: string): number | null {
  if (!text.trim()) return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

/**
 * *text* as the stored value it shows, when the row still holds it: a stored 200
 * or true goes back as a number or boolean, not as "200" or "true".
 */
function storedType(
  text: string,
  stored: StoredValue
): MetricTargetAttributeValue {
  const candidates = Array.isArray(stored) ? stored : [stored];
  const same = candidates.find(
    (v): v is MetricTargetAttributeValue =>
      v !== undefined && v !== null && valueText(v) === text
  );
  return same ?? text;
}

/** The condition as the API takes it, or null while it is incomplete. */
export function conditionFromDraft(
  draft: ConditionDraft,
  operators: ConditionOperatorChoice[]
): MetricTargetCondition | null {
  const field = draft.field.trim();
  const operator = findOperator(draft.op, operators);
  if (!field || !operator) return null;
  if (!operator.takes_value) return { field, op: operator.op };
  if (operator.value_type === VALUE_TYPE.LIST) {
    const values = (Array.isArray(draft.value) ? draft.value : [draft.value])
      .map(v => v.trim())
      .filter(Boolean)
      .map(v => storedType(v, draft.stored));
    return values.length ? { field, op: operator.op, value: values } : null;
  }
  const text = Array.isArray(draft.value)
    ? (draft.value[0] ?? '')
    : draft.value;
  if (operator.value_type === VALUE_TYPE.NUMBER) {
    const value = parsedNumber(text);
    return value === null ? null : { field, op: operator.op, value };
  }
  // A pattern is sent as typed: a space in it is part of what it matches.
  const sent = operator.value_type === VALUE_TYPE.PATTERN ? text : text.trim();
  return sent.trim()
    ? { field, op: operator.op, value: storedType(sent, draft.stored) }
    : null;
}

/** A value kept across an operator change: a list becomes its first entry and back. */
export function valueForOperator(
  value: string | string[],
  operator: ConditionOperatorChoice | undefined
): string | string[] {
  if (!operator || !operator.takes_value) return '';
  if (operator.value_type === VALUE_TYPE.LIST) {
    if (Array.isArray(value)) return value;
    return value.trim() ? [value] : [];
  }
  return Array.isArray(value) ? (value[0] ?? '') : value;
}

/**
 * The target to store. Each part goes only where the SDK accepts it: `name` on a
 * preset, `within` on per-span targets, conditions, `read` and the pass rule on
 * targets with several units. Incomplete condition rows are left out.
 */
export function targetFromDraft(
  draft: TargetDraft,
  choices: ChoiceShape[],
  operators: ConditionOperatorChoice[]
): MetricTarget {
  const target: MetricTarget = { on: draft.on };
  const perSpan = isPerSpanTarget(draft.on, choices);
  if (!isPerUnitTarget(draft.on, choices)) return target;

  const names =
    perSpan && draft.on !== METRIC_TARGET.SPAN ? draftNames(draft) : [];
  if (names.length === 1) target.name = names[0];
  const within = draft.within.trim();
  if (perSpan && within) target.within = within;

  const where = draft.conditions
    .map(c => conditionFromDraft(c, operators))
    .filter((c): c is MetricTargetCondition => c !== null);
  // Several names are one `name in` condition, as the SDK writes them.
  if (names.length > 1) {
    where.unshift({ field: SPECIAL_FIELD.NAME, op: NAME_IN_OP, value: names });
  }
  if (where.length) target.where = where;

  const input = draft.readInput.trim();
  const output = draft.readOutput.trim();
  if (input || output) {
    target.read = {
      ...(input ? { input } : {}),
      ...(output ? { output } : {}),
    };
  }

  if (draft.aggregate !== TARGET_AGGREGATE.ALL) {
    target.aggregate = draft.aggregate;
  }
  if (draft.aggregate === TARGET_AGGREGATE.SHARE) {
    const untouched =
      draft.storedMinShare !== undefined &&
      draft.minSharePercent === sharePercentText(draft.storedMinShare);
    const percent = parsedNumber(draft.minSharePercent);
    if (untouched) target.min_share = draft.storedMinShare;
    else if (percent !== null) target.min_share = percent / 100;
  }
  return target;
}

/** What is wrong with the share that must pass, or null; only asked with aggregate `share`. */
export function shareProblem(draft: TargetDraft): string | null {
  if (draft.aggregate !== TARGET_AGGREGATE.SHARE) return null;
  const percent = parsedNumber(draft.minSharePercent);
  return percent === null || percent <= 0 || percent > 100
    ? 'The share that must pass is a percentage above 0, up to 100.'
    : null;
}

/**
 * What stops the draft from being saved, in words, or null. Only the parts the
 * target shows are checked: a target with one unit hides its conditions and
 * sends none, so a row left there blocks nothing. The API checks the rest
 * (operators, value types, patterns) and names the problem itself.
 */
export function draftProblem(
  draft: TargetDraft,
  registry: ChoiceShape[],
  operators: ConditionOperatorChoice[]
): string | null {
  if (!draft.on) return 'Choose what the metric judges.';
  if (!isPerUnitTarget(draft.on, registry)) return null;
  const complete = draft.conditions.filter(
    c => conditionFromDraft(c, operators) !== null
  ).length;
  if (complete < draft.conditions.length) {
    return 'Finish or remove the incomplete conditions.';
  }
  if (draft.on === METRIC_TARGET.SPAN && complete === 0) {
    return 'Custom spans need at least one condition. To judge the whole trace, choose the whole run.';
  }
  return shareProblem(draft);
}

function scalarKey(value: unknown): unknown {
  return value === undefined || value === null ? null : String(value);
}

/**
 * A target with its parts in one order, so two that mean the same compare equal.
 * Values compare as text, as the API compares them: 200 and "200" are the same.
 */
export function targetKey(target: MetricTarget | null | undefined): string {
  if (!target) return '';
  return JSON.stringify({
    on: target.on,
    name: target.name ?? null,
    within: target.within ?? null,
    where: targetConditions(target).map(c => [
      c.field,
      c.op,
      Array.isArray(c.value) ? c.value.map(scalarKey) : scalarKey(c.value),
    ]),
    read: [target.read?.input ?? null, target.read?.output ?? null],
    aggregate: target.aggregate ?? TARGET_AGGREGATE.ALL,
    min_share: target.min_share ?? null,
  });
}

/** A target without its pass rule: what a saved target holds. Each metric keeps its own rule. */
export function targetDefinition(target: MetricTarget): MetricTarget {
  const { aggregate: _aggregate, min_share: _minShare, ...definition } = target;
  return definition;
}

/** `targetKey` without the pass rule: what a saved target defines. */
export function definitionKey(target: MetricTarget | null | undefined): string {
  if (!target) return '';
  return targetKey(targetDefinition(target));
}

/** A kind row's values: one for `==`, several for `in`; none for any other operator. */
function kindValues(condition: ConditionDraft): string[] {
  if (condition.field.trim() !== SPECIAL_FIELD.KIND) return [];
  if (condition.op === CONDITION_OP.EQ && typeof condition.value === 'string') {
    return [condition.value.trim()];
  }
  if (condition.op === CONDITION_OP.IN && Array.isArray(condition.value)) {
    return condition.value.map(v => v.trim());
  }
  return [];
}

/** A part of the draft a target switch took out, and why it can't apply there. */
export interface RemovedPart {
  /** 'Condition "kind is retrieval"', 'Name "issue_refund"'. */
  part: string;
  reason: string;
}

export interface TargetSwitch {
  draft: TargetDraft;
  /** What no longer applies to the new target, so the builder can say so and undo. */
  removed: RemovedPart[];
}

/** "kind is retrieval": a row as the builder shows it. */
export function conditionWords(condition: ConditionDraft): string {
  const value = Array.isArray(condition.value)
    ? condition.value.join(', ')
    : condition.value.trim();
  const words = `${condition.field.trim()} ${operatorLabel(condition.op)}`;
  return value ? `${words} ${value}` : words;
}

type SwitchShape = ChoiceShape & { label?: string };

/**
 * The draft after choosing *on*, keeping what still applies to it and taking
 * out, with a reason, what can't:
 * - A preset to custom spans: the preset's kind and name become conditions, as
 *   the SDK expands them, unless a kind row already says the same.
 * - To a preset judging one kind: a kind row it implies goes (it would say the
 *   kind twice), and one naming another kind goes, as it would match nothing.
 * - To each turn: kind rows go, as a turn isn't picked by its kind.
 * - To a target with one unit: every condition goes, as it takes none.
 * - A name goes where it no longer narrows (another kind, or a target that
 *   isn't per-span); an agent goes off targets that aren't per-span.
 */
export function switchTarget(
  draft: TargetDraft,
  on: string,
  registry: SwitchShape[],
  operators: ConditionOperatorChoice[]
): TargetSwitch {
  if (on === draft.on) return { draft, removed: [] };
  const eq = defaultOperator(operators);
  const from = registry.find(c => c.on === draft.on);
  const to = registry.find(c => c.on === on);
  const toLabel = to?.label ?? on;
  const removed: RemovedPart[] = [];
  let conditions = draft.conditions;
  let names = draftNames(draft);
  let within = draft.within;

  const drop = (keep: (c: ConditionDraft) => boolean, reason: string) => {
    conditions = conditions.filter(c => {
      if (keep(c)) return true;
      // An unfinished row was never part of the target, so it goes unmentioned.
      const part = `Condition "${conditionWords(c)}"`;
      // Two identical rows are one line in the note.
      const listed = removed.some(r => r.part === part && r.reason === reason);
      if (conditionFromDraft(c, operators) !== null && !listed) {
        removed.push({ part, reason });
      }
      return false;
    });
  };

  if (on === METRIC_TARGET.SPAN) {
    const kind = from?.span_kind;
    const added: ConditionDraft[] = [];
    const saysKind = conditions.some(c => {
      const values = kindValues(c);
      return values.length === 1 && kind !== undefined && values[0] === kind;
    });
    if (kind && eq && !saysKind) {
      added.push({
        ...emptyCondition(eq),
        field: SPECIAL_FIELD.KIND,
        value: kind,
      });
    }
    const several = names.length > 1 && findOperator(NAME_IN_OP, operators);
    if (names.length && eq) {
      added.push({
        ...emptyCondition(several ? NAME_IN_OP : eq),
        field: SPECIAL_FIELD.NAME,
        value: several ? names : names[0],
      });
    }
    names = [];
    conditions = [...added, ...conditions];
    if (conditions.length === 0) conditions = [emptyCondition(eq)];
  } else if (to?.span_kind) {
    // A kind row the preset implies is the preset itself, so it goes unmentioned.
    const implied = new Set([to.span_kind, to.on]);
    conditions = conditions.filter(c => {
      const values = kindValues(c);
      return !(values.length > 0 && values.every(v => implied.has(v)));
    });
    // A row that still allows the preset's kind keeps matching some of its spans.
    drop(c => {
      const values = kindValues(c);
      return values.length === 0 || values.some(v => implied.has(v));
    }, `${toLabel} picks only ${to.span_kind} spans, so it would match nothing.`);
  } else if (on === METRIC_TARGET.REPLY) {
    drop(c => kindValues(c).length === 0, 'A reply is not picked by its kind.');
  }

  if (!isPerUnitTarget(on, registry)) {
    drop(() => false, `${toLabel} is one unit, so it takes no conditions.`);
  }
  const perSpan = isPerSpanTarget(on, registry);
  const sameKind = !!from?.span_kind && from.span_kind === to?.span_kind;
  if (names.length && on !== METRIC_TARGET.SPAN && !sameKind) {
    removed.push({
      part: `${names.length > 1 ? 'Names' : 'Name'} "${names.join('", "')}"`,
      reason: perSpan
        ? `It named a ${from?.span_kind ?? 'span'} span, and ${toLabel} picks ${to?.span_kind} spans.`
        : `${toLabel} isn't judged span by span.`,
    });
    names = [];
  }
  if (within.trim() && !perSpan) {
    removed.push({
      part: `Inside agent "${within.trim()}"`,
      reason: `${toLabel} isn't judged span by span.`,
    });
    within = '';
  }
  return {
    draft: { ...draft, on, ...withNames(names), within, conditions },
    removed,
  };
}

/* ------------------------------------------------------------------------ */
/* Suggestions from the attribute catalogue                                  */
/* ------------------------------------------------------------------------ */

/** One field a condition can read, as the field picker lists it. */
export interface FieldOption {
  field: string;
  label: string;
  /** The group heading: special fields, or a span kind. */
  group: string;
  /** "on 92% · gold, silver, free"; empty for special fields. */
  hint: string;
  /** Unique within the list: a key can show under several kinds. */
  key: string;
}

/** Heading for the special fields in the field picker. */
export const SPECIAL_FIELDS_GROUP = 'Any span';

const HINT_VALUES = 3;

function percent(coverage: number): string {
  return `${Math.round(coverage * 100)}%`;
}

function attributeHint(attribute: SpanAttributeSummary): string {
  const values = attribute.top_values
    .filter(v => !v.truncated)
    .slice(0, HINT_VALUES)
    .map(v => v.value);
  const coverage = `on ${percent(attribute.coverage)}`;
  return values.length ? `${coverage}: ${values.join(', ')}` : coverage;
}

/** The heading for a span kind: the preset that judges it, else the kind. */
export function kindLabel(
  kind: string,
  choices: Pick<MetricTargetChoice, 'span_kind' | 'label'>[]
): string {
  const preset = choices.find(c => c.span_kind === kind)?.label;
  return preset ? `${preset} (${kind})` : kind;
}

/**
 * The fields a condition can read: the special fields first, then each kind's
 * attribute keys from the catalogue, most common first. Keys where nearly every
 * span has its own value (ids) are left out; they can still be typed.
 */
export function fieldOptions(
  specialFields: SpecialFieldChoice[],
  catalogue: SpanAttributeCatalogue | undefined,
  choices: Pick<MetricTargetChoice, 'span_kind' | 'label'>[]
): FieldOption[] {
  const special: FieldOption[] = specialFields.map(f => ({
    field: f.field,
    label: f.label,
    group: SPECIAL_FIELDS_GROUP,
    hint: '',
    key: `special:${f.field}`,
  }));
  const kinds = Object.entries(catalogue?.kinds ?? {}).sort(
    ([, a], [, b]) => b.spans - a.spans
  );
  const attributes = kinds.flatMap(([kind, { attributes: keys }]) =>
    keys
      .filter(a => !a.unique)
      .slice()
      .sort((a, b) => b.coverage - a.coverage)
      .map(a => ({
        field: a.key,
        label: a.key,
        group: kindLabel(kind, choices),
        hint: attributeHint(a),
        key: `${kind}:${a.key}`,
      }))
  );
  return [...special, ...attributes];
}

/** The label a special field shows, or the field itself for an attribute key. */
export function fieldLabel(
  field: string,
  specialFields: SpecialFieldChoice[]
): string {
  return specialFields.find(f => f.field === field)?.label ?? field;
}

/**
 * Values to suggest for a condition on `field`: the kinds the catalogue holds
 * for the kind field, else the field's top values across kinds, most common
 * first. A value the catalogue cut short would never match exactly, and a key
 * whose every span has its own value suggests nothing useful, so neither shows.
 */
export function valueSuggestions(
  field: string,
  catalogue: SpanAttributeCatalogue | undefined
): string[] {
  if (!catalogue || !field) return [];
  if (field === SPECIAL_FIELD.KIND) return Object.keys(catalogue.kinds);
  const counts = new Map<string, number>();
  for (const { attributes } of Object.values(catalogue.kinds)) {
    const attribute = attributes.find(a => a.key === field);
    if (!attribute || attribute.unique) continue;
    for (const v of attribute.top_values) {
      if (v.truncated) continue;
      counts.set(v.value, (counts.get(v.value) ?? 0) + v.count);
    }
  }
  return [...counts.entries()]
    .sort(([, a], [, b]) => b - a)
    .map(([value]) => value);
}

/**
 * Attribute keys to offer for `read`: the ones the target's span kind carries,
 * else every kind's. Unique keys stay: arguments and results differ per span.
 */
export function readKeySuggestions(
  catalogue: SpanAttributeCatalogue | undefined,
  spanKind: string | null
): string[] {
  if (!catalogue) return [];
  const kinds = spanKind
    ? [catalogue.kinds[spanKind]].filter(Boolean)
    : Object.values(catalogue.kinds);
  const keys = new Set<string>();
  kinds.forEach(k => k.attributes.forEach(a => keys.add(a.key)));
  return [...keys].sort();
}

/** The attributes holding a span's own name, ahead of its span name: the SDK's `NAME_KEYS`. */
export const SPAN_NAME_ATTRIBUTES = [
  'ai.tool.name',
  'ai.agent.name',
  'ai.model.name',
] as const;

/** A name the recent spans of a kind carry, and on how many of the sampled ones. */
export interface StepName {
  name: string;
  count: number;
}

/**
 * The names the catalogue's recent spans of `spanKind` carry, most common
 * first: the values of the first name attribute the kind holds. Empty when the
 * kind has none, or no spans yet.
 */
export function stepNames(
  catalogue: SpanAttributeCatalogue | undefined,
  spanKind: string | null | undefined
): StepName[] {
  if (!catalogue || !spanKind) return [];
  const attributes = catalogue.kinds[spanKind]?.attributes ?? [];
  const named = SPAN_NAME_ATTRIBUTES.map(key =>
    attributes.find(a => a.key === key)
  ).find(a => a !== undefined && a.top_values.length > 0);
  return (named?.top_values ?? [])
    .filter(v => !v.truncated)
    .map(v => ({ name: v.value, count: v.count }));
}

/** How a condition names an attribute explicitly: the SDK's `ATTRIBUTE_PREFIX`. */
export const ATTRIBUTE_FIELD_PREFIX = 'attributes.';

/**
 * The attribute keys the draft's conditions read that no recent span carries,
 * as the API's save warnings find them. Empty until the catalogue is known.
 */
export function unknownAttributeKeys(
  draft: TargetDraft,
  specialFields: Pick<SpecialFieldChoice, 'field'>[],
  catalogue: SpanAttributeCatalogue | undefined
): string[] {
  if (!catalogue) return [];
  const known = new Set(
    Object.values(catalogue.kinds).flatMap(k => k.attributes.map(a => a.key))
  );
  const special = new Set(specialFields.map(f => f.field));
  const keys = draft.conditions
    .map(c => c.field.trim())
    .filter(field => field && !special.has(field))
    .map(field =>
      field.startsWith(ATTRIBUTE_FIELD_PREFIX)
        ? field.slice(ATTRIBUTE_FIELD_PREFIX.length)
        : field
    )
    .filter(key => !known.has(key));
  return [...new Set(keys)];
}

/** Parts of a draft Refine holds, each counted when not at its default. */
export function refinedParts(
  draft: TargetDraft,
  {
    perSpan,
    custom,
    operators,
  }: {
    perSpan: boolean;
    custom: boolean;
    operators: ConditionOperatorChoice[];
  }
): number {
  const conditions =
    !custom &&
    draft.conditions.some(c => conditionFromDraft(c, operators) !== null);
  const within = perSpan && !!draft.within.trim();
  const reads = !!draft.readInput.trim() || !!draft.readOutput.trim();
  const rule = draft.aggregate !== TARGET_AGGREGATE.ALL;
  return [conditions, within, reads, rule].filter(Boolean).length;
}

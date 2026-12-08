'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import AddIcon from '@mui/icons-material/Add';
import type {
  ConditionOperatorChoice,
  SpecialFieldChoice,
} from '@/utils/api-client/interfaces/metric';
import type { SpanAttributeCatalogue } from '@/utils/api-client/interfaces/telemetry';
import type { TargetApiError } from '@/utils/error-utils';
import {
  type ConditionDraft,
  type FieldOption,
  defaultOperator,
  emptyCondition,
  valueSuggestions,
} from '@/utils/metric-target-draft';
import TargetConditionRow, {
  ConditionGridHeader,
} from '@/app/(protected)/metrics/components/TargetConditionRow';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';

const NO_STRINGS: string[] = [];

interface TargetConditionListProps {
  conditions: ConditionDraft[];
  onChange: (conditions: ConditionDraft[]) => void;
  operators: ConditionOperatorChoice[];
  specialFields: SpecialFieldChoice[];
  fieldOptions: FieldOption[];
  catalogue: SpanAttributeCatalogue | undefined;
  /** The group's accessible name: a label, or the id of an element naming it. */
  name: { label: string } | { labelledBy: string };
  showErrors?: boolean;
  /** The API's refusal, shown on the row it names. */
  apiError?: TargetApiError | null;
  /** Shown above the rows (such as a note when there are none). */
  before?: React.ReactNode;
  /** More buttons beside "Add condition". */
  actions?: React.ReactNode;
}

/** Condition rows on one grid, with "Add condition"; focus stays near a removed row. */
export default function TargetConditionList({
  conditions,
  onChange,
  operators,
  specialFields,
  fieldOptions,
  catalogue,
  name,
  showErrors = false,
  apiError = null,
  before,
  actions,
}: TargetConditionListProps) {
  // After a row is removed, focus moves to the next row's remove button, else
  // the previous one's, else "Add condition", never to the page's top.
  const removeButtons = React.useRef(new Map<string, HTMLButtonElement>());
  const addButton = React.useRef<HTMLButtonElement>(null);
  const focusAfterRemove = React.useRef<string | null | undefined>(undefined);
  React.useEffect(() => {
    const next = focusAfterRemove.current;
    if (next === undefined) return;
    focusAfterRemove.current = undefined;
    const button = next ? removeButtons.current.get(next) : addButton.current;
    button?.focus();
  }, [conditions]);

  const removeCondition = (index: number) => {
    focusAfterRemove.current =
      conditions[index + 1]?.id ?? conditions[index - 1]?.id ?? null;
    onChange(conditions.filter((_c, i) => i !== index));
  };

  return (
    <Box
      role="group"
      aria-label={'label' in name ? name.label : undefined}
      aria-labelledby={'labelledBy' in name ? name.labelledBy : undefined}
      sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      {before}
      {conditions.length > 0 && <ConditionGridHeader />}
      {conditions.map((condition, i) => (
        <TargetConditionRow
          key={condition.id}
          index={i + 1}
          condition={condition}
          operators={operators}
          specialFields={specialFields}
          fieldOptions={fieldOptions}
          suggestions={
            condition.field
              ? valueSuggestions(condition.field, catalogue)
              : NO_STRINGS
          }
          showErrors={showErrors}
          apiError={apiError?.condition === i + 1 ? apiError.message : null}
          onChange={next =>
            onChange(conditions.map(c => (c.id === condition.id ? next : c)))
          }
          onRemove={() => removeCondition(i)}
          removeButtonRef={button => {
            if (button) removeButtons.current.set(condition.id, button);
            else removeButtons.current.delete(condition.id);
          }}
        />
      ))}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        <Button
          ref={addButton}
          size="small"
          variant="outlined"
          startIcon={<AddIcon />}
          sx={sectionEditButtonSx}
          onClick={() =>
            onChange([
              ...conditions,
              emptyCondition(defaultOperator(operators)),
            ])
          }
          disabled={operators.length === 0}
        >
          Add condition
        </Button>
        {actions}
      </Box>
    </Box>
  );
}

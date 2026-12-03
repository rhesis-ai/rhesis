'use client';

import * as React from 'react';
import ExpectedToolCallsList from '@/components/tests/ExpectedToolCallsList';
import { type DraftList, listCalls } from './expected-tool-calls-draft';
import ToolCallListEditor from './ToolCallListEditor';
import { SPEC_COPY } from './strings';

interface ToolCallsFieldProps {
  list: DraftList;
  onChange: (list: DraftList) => void;
  label: string;
  idPrefix: string;
  isEditing: boolean;
  showErrors: boolean;
}

/** Expected tool calls: the list editor while editing, else the list when it says anything. */
export default function ToolCallsField({
  list,
  onChange,
  label,
  idPrefix,
  isEditing,
  showErrors,
}: ToolCallsFieldProps) {
  if (isEditing) {
    return (
      <ToolCallListEditor
        list={list}
        onChange={onChange}
        label={label}
        idPrefix={idPrefix}
        emptyHint={SPEC_COPY.NO_CALLS_HINT}
        showErrors={showErrors}
      />
    );
  }
  const calls = listCalls(list);
  return calls === null ? null : (
    <ExpectedToolCallsList calls={calls} label={label} />
  );
}

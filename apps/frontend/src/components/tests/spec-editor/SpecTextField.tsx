'use client';

import * as React from 'react';
import { TextField } from '@mui/material';
import ViewField from '@/components/common/ViewField';

interface SpecTextFieldProps {
  label: string;
  value: string | null | undefined;
  onChange: (value: string) => void;
  isEditing: boolean;
  helperText?: string;
  maxLength?: number;
  required?: boolean;
  error?: string | null;
  disabled?: boolean;
  /** In view mode, show the field even when empty. */
  alwaysShow?: boolean;
}

/** A text field of the test editor: a text box while editing, a read-only field otherwise. */
export default function SpecTextField({
  label,
  value,
  onChange,
  isEditing,
  helperText,
  maxLength,
  required = false,
  error = null,
  disabled = false,
  alwaysShow = false,
}: SpecTextFieldProps) {
  const text = value ?? '';
  if (!isEditing) {
    return text.trim() || alwaysShow ? (
      <ViewField label={label} value={text} multiline />
    ) : null;
  }
  const count = maxLength ? ` · ${text.length} / ${maxLength}` : '';
  return (
    <TextField
      fullWidth
      multiline
      minRows={2}
      label={label}
      value={text}
      required={required}
      disabled={disabled}
      onChange={e => onChange(e.target.value)}
      error={!!error}
      helperText={error ?? (helperText ? `${helperText}${count}` : undefined)}
      slotProps={{ htmlInput: maxLength ? { maxLength } : undefined }}
    />
  );
}

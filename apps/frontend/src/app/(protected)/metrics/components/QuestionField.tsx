'use client';

import * as React from 'react';
import { Box, FormHelperText, Link, Typography, useTheme } from '@mui/material';
import { alpha, type Theme } from '@mui/material/styles';
import {
  Mention,
  MentionsInput,
  type SuggestionDataItem,
} from 'react-mentions';
import {
  MentionSuggestions,
  mentionInputStyle,
} from '@/components/common/mention-input-style';
import {
  namesIn,
  offeredNames,
  QUESTION_NAME_PATTERN,
  QUESTION_NAMES,
  questionNameLabel,
  questionProblem,
  questionRuns,
  type QuestionName,
} from '@/constants/question-names';

/** Where react-mentions puts copied text with its names as saved. */
const MENTIONS_CLIPBOARD = 'text/react-mentions';

const COPY = {
  TYPE_AT_BEFORE: 'Type ',
  TYPE_AT_AFTER: ' to compare with what the test expects',
  LIST: 'What the test expects',
};

interface QuestionFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** What the metric judges, which decides what the list offers. */
  target: string;
  minRows?: number;
  required?: boolean;
  /** The label is already on the page, so only screen readers get it here. */
  hideLabel?: boolean;
  /** Shown instead of when the metric runs. */
  error?: string | null;
  /** Shown while the text names nothing. */
  helperText?: string;
}

const nameTint = (theme: Theme) => ({
  backgroundColor: alpha(
    theme.palette.primary.main,
    theme.palette.action.focusOpacity
  ),
  borderRadius: `${theme.shape.borderRadius}px`,
});

/**
 * A judge's text. Typing @ picks a value from the test; it shows as "@Expected response" and
 * is saved as `{{ expected.response }}`, which is also what copying it gives.
 */
export default function QuestionField({
  label,
  value,
  onChange,
  target,
  minRows = 4,
  required = false,
  hideLabel = false,
  error = null,
  helperText,
}: QuestionFieldProps) {
  const theme = useTheme();
  const id = React.useId();
  const inputRef = React.useRef<HTMLTextAreaElement | null>(null);
  const [portalHost, setPortalHost] = React.useState<HTMLElement | null>(null);
  const [focused, setFocused] = React.useState(false);

  React.useEffect(() => setPortalHost(document.body), []);

  React.useEffect(() => {
    // After react-mentions, which gives other apps the names as shown.
    const asSaved = (event: ClipboardEvent) => {
      if (event.target !== inputRef.current) return;
      const saved = event.clipboardData?.getData(MENTIONS_CLIPBOARD);
      if (saved) event.clipboardData?.setData('text/plain', saved);
    };
    window.addEventListener('copy', asSaved);
    window.addEventListener('cut', asSaved);
    return () => {
      window.removeEventListener('copy', asSaved);
      window.removeEventListener('cut', asSaved);
    };
  }, []);

  const message = error ?? questionProblem(value, target);
  const offered = offeredNames(target);

  const suggestions = (search: string): SuggestionDataItem[] => {
    // "@ home" is text: a name starts right after the @.
    if (/^\s/.test(search)) return [];
    const used = namesIn(value);
    const word = search.trim().toLowerCase();
    return offered
      .filter(
        name =>
          !used.includes(name) &&
          QUESTION_NAMES[name].label.toLowerCase().includes(word)
      )
      .map(name => ({ id: name, display: QUESTION_NAMES[name].label }));
  };

  const openList = () => {
    const input = inputRef.current;
    if (!input) return;
    input.focus();
    const before = input.value.slice(0, input.selectionStart ?? 0);
    // As typed, so the field's own handling opens the list at the cursor.
    document.execCommand(
      'insertText',
      false,
      before && !/\s$/.test(before) ? ' @' : '@'
    );
    // The field looks for a name to complete when the cursor moves, which React reads
    // from a key press.
    requestAnimationFrame(() =>
      input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }))
    );
  };

  const borderColor = message
    ? theme.palette.error.main
    : focused
      ? theme.palette.primary.main
      : theme.palette.divider;

  return (
    <Box>
      {!hideLabel && (
        <Typography
          component="label"
          htmlFor={`${id}-input`}
          variant="subtitle2"
          color={message ? 'error' : undefined}
          sx={{ display: 'block', mb: 1 }}
        >
          {label}
          {required && ' *'}
        </Typography>
      )}
      <MentionsInput
        id={`${id}-input`}
        value={value}
        onChange={(_event, next) => onChange(next)}
        inputRef={(element: HTMLTextAreaElement | null) => {
          inputRef.current = element;
        }}
        allowSpaceInQuery
        allowSuggestionsAboveCursor
        suggestionsPortalHost={portalHost ?? undefined}
        required={required}
        aria-invalid={message ? true : undefined}
        aria-label={hideLabel ? label : undefined}
        aria-describedby={`${id}-hint`}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        style={mentionInputStyle(theme, { minRows, borderColor })}
        customSuggestionsContainer={(children: React.ReactNode) => (
          <MentionSuggestions>{children}</MentionSuggestions>
        )}
        a11ySuggestionsListLabel={COPY.LIST}
      >
        <Mention
          trigger="@"
          data={(
            search: string,
            callback: (data: SuggestionDataItem[]) => void
          ) => callback(suggestions(search))}
          renderSuggestion={(item, _search, _display, _index, active) => {
            const { label: name, hint } =
              QUESTION_NAMES[item.id as QuestionName];
            return (
              <Box
                sx={{
                  px: 1.5,
                  py: 0.75,
                  cursor: 'pointer',
                  bgcolor: active ? 'action.hover' : 'transparent',
                }}
              >
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {name}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {hint}
                </Typography>
              </Box>
            );
          }}
          markup="{{ __id__ }}"
          regex={QUESTION_NAME_PATTERN}
          displayTransform={questionNameLabel}
          style={nameTint(theme)}
        />
      </MentionsInput>
      <Box aria-live="polite" sx={{ mt: 0.75 }}>
        <FormHelperText id={`${id}-hint`} error={!!message} sx={{ m: 0 }}>
          {message ?? questionRuns(value) ?? helperText}
        </FormHelperText>
      </Box>
      {offered.length > 0 && (
        <Link
          component="button"
          type="button"
          variant="caption"
          color="text.secondary"
          underline="hover"
          sx={{ py: 0.5 }}
          // Keeps the cursor where it is in the text.
          onMouseDown={(event: React.MouseEvent) => event.preventDefault()}
          onClick={openList}
        >
          {COPY.TYPE_AT_BEFORE}
          <Box component="span" sx={{ color: 'primary.main', fontWeight: 600 }}>
            @
          </Box>
          {COPY.TYPE_AT_AFTER}
        </Link>
      )}
    </Box>
  );
}

/** A saved text to read: its names as "@Expected response". */
export function QuestionText({ text }: { text: string }) {
  const theme = useTheme();
  // Splitting on a captured group leaves the names at the odd places.
  const parts = text.split(new RegExp(QUESTION_NAME_PATTERN, 'g'));
  return (
    <>
      {parts.map((part, index) =>
        index % 2 ? (
          <Box
            component="span"
            // The text never reorders, and a name can repeat.
            // eslint-disable-next-line react/no-array-index-key
            key={index}
            sx={{ color: 'primary.main', px: 0.5 }}
            style={nameTint(theme)}
          >
            {questionNameLabel(part)}
          </Box>
        ) : (
          part
        )
      )}
    </>
  );
}

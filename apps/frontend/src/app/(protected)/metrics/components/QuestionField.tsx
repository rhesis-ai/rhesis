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
  acceptOffer,
  ALSO_CALLED,
  QUESTION_NAME,
  isExpected,
  namesIn,
  offeredNames,
  plainWordOffer,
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
  FROM_TEST: 'From the test',
  FROM_CONVERSATION: 'From the conversation',
  TYPE_AT_BEFORE: 'Type ',
  TYPE_AT_AFTER: ' to ask for more',
  LIST: 'What the judge can be given',
  ONLY_WHERE: 'Only run where the test has one?',
  NOT_GIVEN: (label: string) =>
    `The judge does not get the test’s ${label.toLowerCase()} yet.`,
  NOT_GIVEN_ANY: 'The judge does not get what the test expects yet.',
  USE: (label: string) => `Use ${label}`,
  KEEP: 'Keep my words',
};

interface QuestionFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** What the metric judges, which decides what the list offers. */
  target: string;
  /** The metric's other texts, which can name values too. */
  alsoSays?: (string | null | undefined)[];
  minRows?: number;
  required?: boolean;
  /** The label is already on the page, so only screen readers get it here. */
  hideLabel?: boolean;
  /** Shown instead of when the metric runs. */
  error?: string | null;
}

/** Room to tap: the text alone is lower than a finger needs. */
const LINK_SX = { py: 0.5 } as const;

const nameTint = (theme: Theme) => ({
  backgroundColor: alpha(
    theme.palette.primary.main,
    theme.palette.action.focusOpacity
  ),
  borderRadius: `${theme.shape.borderRadius}px`,
});

function offerText(name: QuestionName, text: string): string {
  if (name === QUESTION_NAME.EXPECTED) return COPY.NOT_GIVEN_ANY;
  // Naming nothing the test expects, the judge already gets the expected response.
  return name === QUESTION_NAME.EXPECTED_RESPONSE &&
    !namesIn(text).some(isExpected)
    ? COPY.ONLY_WHERE
    : COPY.NOT_GIVEN(QUESTION_NAMES[name].label);
}

/**
 * A judge's question. Typing @ picks a value from the test or the conversation, as in
 * annotations; it shows as "@Expected response" and is saved as `{{ expected.response }}`,
 * which is also what copying it gives.
 */
export default function QuestionField({
  label,
  value,
  onChange,
  target,
  alsoSays = [],
  minRows = 4,
  required = false,
  hideLabel = false,
  error = null,
}: QuestionFieldProps) {
  const theme = useTheme();
  const id = React.useId();
  const inputRef = React.useRef<HTMLTextAreaElement | null>(null);
  const [kept, setKept] = React.useState<QuestionName[]>([]);
  const [portalHost, setPortalHost] = React.useState<HTMLElement | null>(null);
  const [focused, setFocused] = React.useState(false);
  const [listOpen, setListOpen] = React.useState(false);
  const shown = React.useRef<QuestionName[]>([]);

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

  const whole = [value, ...alsoSays].join('\n');
  const problem = questionProblem(whole, target);
  const found = plainWordOffer(value, target);
  const offer = found && !listOpen && !kept.includes(found.name) ? found : null;
  const message = error ?? problem;

  const suggestions = (search: string): SuggestionDataItem[] => {
    const used = namesIn(value);
    const word = search.trim().toLowerCase();
    // "@ home" is text: a name starts right after the @.
    const names = /^\s/.test(search)
      ? []
      : offeredNames(target).filter(
          name =>
            !used.includes(name) &&
            (name.includes(word) ||
              QUESTION_NAMES[name].label.toLowerCase().includes(word) ||
              (ALSO_CALLED[name] ?? []).some(other => other.includes(word)))
        );
    shown.current = names;
    return names.map(name => ({
      id: name,
      display: QUESTION_NAMES[name].label,
    }));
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
        aria-describedby={`${id}-hint ${id}-offer`}
        onFocus={() => setFocused(true)}
        onBlur={() => {
          setFocused(false);
          setListOpen(false);
        }}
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
          ) => {
            const items = suggestions(search);
            setListOpen(items.length > 0);
            callback(items);
          }}
          onAdd={() => setListOpen(false)}
          renderSuggestion={(item, _search, _display, index, active) => {
            const name = item.id as QuestionName;
            const previous = shown.current[index - 1];
            const first =
              index === 0 ||
              (previous && isExpected(previous) !== isExpected(name));
            return (
              <Box>
                {first && (
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ display: 'block', px: 1.5, pt: 1, pb: 0.5 }}
                  >
                    {isExpected(name) ? COPY.FROM_TEST : COPY.FROM_CONVERSATION}
                  </Typography>
                )}
                <Box
                  sx={{
                    px: 1.5,
                    py: 0.75,
                    cursor: 'pointer',
                    bgcolor: active ? 'action.hover' : 'transparent',
                  }}
                >
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {QUESTION_NAMES[name].label}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {QUESTION_NAMES[name].hint}
                  </Typography>
                </Box>
              </Box>
            );
          }}
          markup="{{ __id__ }}"
          regex={QUESTION_NAME_PATTERN}
          displayTransform={questionNameLabel}
          style={nameTint(theme)}
        />
      </MentionsInput>
      <Box
        aria-live="polite"
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'baseline',
          columnGap: 1,
          mt: 0.75,
        }}
      >
        <FormHelperText id={`${id}-hint`} error={!!message} sx={{ m: 0 }}>
          {message ?? questionRuns(whole, target)}
        </FormHelperText>
        {offer ? (
          <>
            <Typography
              id={`${id}-offer`}
              variant="caption"
              color="text.secondary"
            >
              {offerText(offer.name, whole)}
            </Typography>
            <Link
              component="button"
              type="button"
              variant="caption"
              sx={LINK_SX}
              onClick={() => {
                onChange(acceptOffer(value, offer));
                inputRef.current?.focus();
              }}
            >
              {COPY.USE(QUESTION_NAMES[offer.name].label)}
            </Link>
            <Link
              component="button"
              type="button"
              variant="caption"
              color="text.secondary"
              sx={LINK_SX}
              onClick={() => {
                setKept(prev => [...prev, offer.name]);
                inputRef.current?.focus();
              }}
            >
              {COPY.KEEP}
            </Link>
          </>
        ) : (
          <Link
            component="button"
            type="button"
            variant="caption"
            color="text.secondary"
            underline="hover"
            sx={LINK_SX}
            // Keeps the cursor where it is in the question.
            onMouseDown={(event: React.MouseEvent) => event.preventDefault()}
            onClick={openList}
          >
            {COPY.TYPE_AT_BEFORE}
            <Box
              component="span"
              sx={{ color: 'primary.main', fontWeight: 600 }}
            >
              @
            </Box>
            {COPY.TYPE_AT_AFTER}
          </Link>
        )}
      </Box>
    </Box>
  );
}

/** A saved question to read: its names as "@Expected response". */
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
            sx={{
              color: 'primary.main',
              px: 0.5,
            }}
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

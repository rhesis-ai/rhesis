'use client';

import {
  ANNOTATION_TARGET_TYPES,
  AnnotationTargetType,
} from '@/utils/api-client/interfaces/annotation';
import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { MentionsInput, Mention, SuggestionDataItem } from 'react-mentions';
import { Box, Typography, useTheme, FormHelperText } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { BORDER_RADIUS } from '@/styles/theme';
export interface MentionOption {
  id: string;
  display: string;
  type: 'user' | 'metric' | 'reply';
}

/**
 * Convert a display name to a URL-safe mention ID.
 * e.g. "Goal Achievement" -> "goal-achievement"
 */
export function toMentionId(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/(^-|-$)/g, '');
}

interface MentionTextInputProps {
  value: string;
  onChange: (value: string) => void;
  mentionableUsers?: MentionOption[];
  mentionableMetrics?: MentionOption[];
  mentionableTurns?: MentionOption[];
  placeholder?: string;
  label?: string;
  minRows?: number;
  disabled?: boolean;
  error?: boolean;
  helperText?: string;
}

interface ExtendedSuggestionDataItem extends SuggestionDataItem {
  type: 'user' | 'metric' | 'reply';
}

const GROUP_LABELS: Record<string, string> = {
  user: 'Users',
  metric: 'Metrics',
  reply: 'Replies',
};

const TYPE_ORDER: Record<string, number> = {
  user: 0,
  metric: 1,
  reply: 2,
};

export default function MentionTextInput({
  value,
  onChange,
  mentionableUsers = [],
  mentionableMetrics = [],
  mentionableTurns = [],
  placeholder = 'Type @ to mention users, metrics, or replies...',
  label,
  minRows = 4,
  disabled = false,
  error = false,
  helperText,
}: MentionTextInputProps) {
  const theme = useTheme();
  const helperId = useId();

  const combinedData: ExtendedSuggestionDataItem[] = useMemo(() => {
    const items: ExtendedSuggestionDataItem[] = [
      ...mentionableUsers.map(u => ({
        id: `user:${u.id}`,
        display: u.display,
        type: 'user' as const,
      })),
      ...mentionableMetrics.map(m => ({
        id: `metric:${m.id}`,
        display: m.display,
        type: 'metric' as const,
      })),
      ...mentionableTurns.map(t => ({
        id: `reply:${t.id}`,
        display: t.display,
        type: 'reply' as const,
      })),
    ];
    items.sort(
      (a, b) =>
        TYPE_ORDER[a.type] - TYPE_ORDER[b.type] ||
        (a.display ?? '').localeCompare(b.display ?? '')
    );
    return items;
  }, [mentionableUsers, mentionableMetrics, mentionableTurns]);

  const handleChange = useCallback(
    (_event: { target: { value: string } }) => {
      onChange(_event.target.value);
    },
    [onChange]
  );

  const typeColors = useMemo(() => getMentionTypeStyles(theme).colors, [theme]);

  const filteredDataRef = useRef<ExtendedSuggestionDataItem[]>([]);

  const renderSuggestion = useCallback(
    (
      suggestion: SuggestionDataItem,
      _search: string,
      _highlightedDisplay: React.ReactNode,
      index: number,
      focused: boolean
    ) => {
      const item = suggestion as ExtendedSuggestionDataItem;
      const prevItem = index > 0 ? filteredDataRef.current[index - 1] : null;
      const showGroupHeader = !prevItem || prevItem.type !== item.type;

      return (
        <Box>
          {showGroupHeader && (
            <Typography
              variant="caption"
              sx={{
                display: 'block',
                px: 1.5,
                pt: index > 0 ? 1 : 0.5,
                pb: 0.5,
                fontWeight: theme.typography.fontWeightBold,
                color: theme.palette.text.secondary,
                textTransform: 'uppercase',
                letterSpacing: 0.5,
                fontSize: theme.typography.caption.fontSize,
                pointerEvents: 'none',
              }}
            >
              {GROUP_LABELS[item.type]}
            </Typography>
          )}
          <Box
            sx={{
              px: 1.5,
              py: 0.75,
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              backgroundColor: focused
                ? theme.palette.action.hover
                : 'transparent',
              cursor: 'pointer',
              '&:hover': {
                backgroundColor: theme.palette.action.hover,
              },
            }}
          >
            <Box
              sx={{
                width: theme.spacing(1),
                height: theme.spacing(1),
                borderRadius: theme.shape.circular,
                backgroundColor: typeColors[item.type],
                flexShrink: 0,
              }}
            />
            <Typography variant="body2">{item.display ?? ''}</Typography>
          </Box>
        </Box>
      );
    },
    [theme, typeColors]
  );

  const mentionHighlightStyle = useMemo(
    () => ({
      backgroundColor: alpha(
        theme.palette.primary.main,
        theme.palette.action.activatedOpacity
      ),
      borderRadius: `${theme.shape.borderRadius}px`,
      position: 'relative' as const,
      zIndex: 1,
    }),
    [theme]
  );

  const containerRef = useRef<HTMLDivElement>(null);
  const [portalHost, setPortalHost] = useState<HTMLElement | null>(null);

  useEffect(() => {
    setPortalHost(document.body);
  }, []);

  const mentionTypeMap = useMemo(() => {
    const map = new Map<string, 'user' | 'metric' | 'reply'>();
    const regex =
      /@\[([^\]]+)\]\(((?:user|metric|reply):[^)]*(?:\([^)]*\))*[^)]*)\)/g;
    let match;
    while ((match = regex.exec(value)) !== null) {
      map.set(
        `@${match[1]}`,
        match[2].split(':')[0] as 'user' | 'metric' | 'reply'
      );
    }
    return map;
  }, [value]);

  const applyHighlightColors = useCallback(() => {
    if (!containerRef.current || mentionTypeMap.size === 0) return;
    const mentionElements = containerRef.current.querySelectorAll('strong');
    mentionElements.forEach(el => {
      const text = el.textContent?.trim();
      if (text && mentionTypeMap.has(text)) {
        const type = mentionTypeMap.get(text);
        if (!type) return;
        const color = typeColors[type];
        el.style.backgroundColor = alpha(
          color,
          Math.max(theme.palette.action.selectedOpacity, 0.12)
        );
        el.style.color = color;
        el.style.borderRadius = BORDER_RADIUS.pill;
      }
    });
  }, [mentionTypeMap, typeColors, theme]);

  useEffect(() => {
    applyHighlightColors();
    if (!containerRef.current) return;
    const observer = new MutationObserver(applyHighlightColors);
    observer.observe(containerRef.current, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    return () => observer.disconnect();
  }, [applyHighlightColors]);

  const borderColor = error ? theme.palette.error.main : theme.palette.divider;

  const focusBorderColor = error
    ? theme.palette.error.main
    : theme.palette.primary.main;

  const verticalPadding = theme.spacing(1.5);
  // The theme's line height may already carry a unit (e.g. "1.375rem"); adding "em" to
  // that made the calc invalid, so the field collapsed to a single line.
  const bodyLineHeight = theme.typography.body2.lineHeight;
  const rowHeight =
    typeof bodyLineHeight === 'number' ? `${bodyLineHeight}em` : bodyLineHeight;
  const minHeight = `calc(${minRows} * ${rowHeight} + ${verticalPadding} * 2)`;
  // Fixed border width (color-only change on focus) avoids the 1px layout
  // shift that previously caused a visible jump when the field gained focus.
  const borderWidth = theme.spacing(0.25);

  return (
    <Box ref={containerRef}>
      {label && (
        <Typography
          variant="body2"
          fontWeight={600}
          sx={{ mb: 1, color: error ? theme.palette.error.main : undefined }}
        >
          {label}
        </Typography>
      )}
      <MentionsInput
        value={value}
        onChange={handleChange}
        placeholder={placeholder}
        disabled={disabled}
        suggestionsPortalHost={portalHost ?? undefined}
        aria-invalid={error || undefined}
        aria-describedby={helperText ? helperId : undefined}
        style={{
          control: {
            fontSize: theme.typography.body1.fontSize,
            fontFamily: theme.typography.fontFamily,
            minHeight,
          },
          input: {
            padding: `${theme.spacing(1.5)} ${theme.spacing(1.75)}`,
            border: `${borderWidth} solid ${borderColor}`,
            borderRadius: `${theme.shape.borderRadius}px`,
            outline: 'none',
            fontSize: theme.typography.body2.fontSize,
            fontFamily: theme.typography.fontFamily,
            lineHeight: String(theme.typography.body2.lineHeight),
            color: theme.palette.text.primary,
            backgroundColor: 'transparent',
            overflow: 'auto',
            minHeight,
          },
          highlighter: {
            padding: `${theme.spacing(1.5)} ${theme.spacing(1.75)}`,
            border: `${borderWidth} solid transparent`,
            borderRadius: `${theme.shape.borderRadius}px`,
            fontSize: theme.typography.body2.fontSize,
            fontFamily: theme.typography.fontFamily,
            lineHeight: String(theme.typography.body2.lineHeight),
            minHeight,
            pointerEvents: 'none' as const,
          },
          suggestions: {
            backgroundColor: 'transparent',
            borderRadius: `${theme.shape.borderRadius * 2}px`,
            overflow: 'hidden',
            zIndex: theme.zIndex.modal + 1,
            list: {
              backgroundColor: 'transparent',
              border: 'none',
              padding: 0,
              margin: 0,
              listStyleType: 'none',
            },
          },
          '&multiLine': {
            control: {
              minHeight,
            },
            input: {
              minHeight,
              overflow: 'auto',
            },
            highlighter: {
              minHeight,
              pointerEvents: 'none' as const,
            },
          },
        }}
        customSuggestionsContainer={(children: React.ReactNode) => (
          <Box
            sx={{
              py: 0.5,
              maxHeight: theme.spacing(30),
              overflow: 'auto',
              backgroundColor: theme.palette.background.paper,
              borderRadius: `${theme.shape.borderRadius * 2}px`,
              boxShadow: [
                `0 0 ${theme.spacing(1)} ${alpha(theme.palette.primary.main, theme.palette.action.selectedOpacity * 2)}`,
                `0 0 ${theme.spacing(3)} ${alpha(theme.palette.primary.main, theme.palette.action.selectedOpacity)}`,
              ].join(', '),
              '&::-webkit-scrollbar': {
                width: theme.spacing(0.75),
              },
              '&::-webkit-scrollbar-thumb': {
                background: theme.palette.divider,
                borderRadius: theme.shape.borderRadius,
              },
            }}
          >
            {children}
          </Box>
        )}
        a11ySuggestionsListLabel="Mention suggestions"
        onFocus={(e: React.FocusEvent<HTMLElement>) => {
          const target = e.target as HTMLElement;
          if (target.style) {
            target.style.borderColor = focusBorderColor;
          }
        }}
        onBlur={(e: React.FocusEvent<HTMLElement>) => {
          const target = e.target as HTMLElement;
          if (target.style) {
            target.style.borderColor = borderColor;
          }
        }}
      >
        <Mention
          trigger="@"
          data={(
            search: string,
            callback: (data: SuggestionDataItem[]) => void
          ) => {
            const filtered = combinedData.filter(item =>
              (item.display ?? '').toLowerCase().includes(search.toLowerCase())
            );
            filteredDataRef.current = filtered;
            callback(filtered);
          }}
          renderSuggestion={renderSuggestion}
          markup="@[__display__](__id__)"
          displayTransform={(_id: string, display: string) => `@${display}`}
          appendSpaceOnAdd
          style={mentionHighlightStyle}
        />
      </MentionsInput>
      {helperText && (
        <FormHelperText
          id={helperId}
          error={error}
          sx={{ mx: 1.75, mt: 0.375 }}
        >
          {helperText}
        </FormHelperText>
      )}
    </Box>
  );
}

/**
 * Readable mention colors — metrics use primary (not secondary orange).
 */
export function getMentionTypeStyles(theme: {
  palette: {
    success: { main: string };
    primary: { main: string };
    info: { main: string };
    action: { selectedOpacity: number };
  };
}) {
  const bgOpacity = Math.max(theme.palette.action.selectedOpacity, 0.12);
  return {
    colors: {
      user: theme.palette.success.main,
      metric: theme.palette.primary.main,
      reply: theme.palette.info.main,
    },
    backgrounds: {
      user: alpha(theme.palette.success.main, bgOpacity),
      metric: alpha(theme.palette.primary.main, bgOpacity),
      reply: alpha(theme.palette.info.main, bgOpacity),
    },
  };
}

/**
 * Render review text with styled mention chips.
 * Parses @[Display](type:id) patterns and renders them as colored spans.
 */
export function renderMentionText(
  text: string,
  typeColors: Record<string, string>,
  typeBackgrounds: Record<string, string>
): React.ReactNode {
  const mentionRegex =
    /@\[([^\]]+)\]\(((?:user|metric|reply|turn):.+?)\)(?=\s|@\[|$)/g;
  const parts: React.ReactNode[] = [];
  let lastIndex = 0;
  let match;

  while ((match = mentionRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index));
    }
    const display = match[1];
    const id = match[2];
    // Comments written before replies were named say "turn".
    const raw = id.split(':')[0];
    const type = (raw === 'turn' ? 'reply' : raw) as
      | 'user'
      | 'metric'
      | 'reply';

    parts.push(
      <Box
        component="span"
        key={`mention-${match.index}`}
        sx={{
          color: typeColors[type] || 'inherit',
          backgroundColor: typeBackgrounds[type] || 'transparent',
          borderRadius: BORDER_RADIUS.pill,
          px: 0.75,
          py: 0.25,
          fontWeight: 600,
          fontSize: 'inherit',
          whiteSpace: 'nowrap',
          lineHeight: 1.4,
        }}
      >
        @{display}
      </Box>
    );
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }

  return parts.length > 0 ? <>{parts}</> : text;
}

/** Theme-aware mention renderer for grids and drawers. */
export function MentionText({ text }: { text: string }) {
  const theme = useTheme();
  const { colors, backgrounds } = useMemo(
    () => getMentionTypeStyles(theme),
    [theme]
  );
  return <>{renderMentionText(text, colors, backgrounds)}</>;
}

export interface InferredTarget {
  type: AnnotationTargetType;
  reference: string | null;
}

/**
 * Infer what an annotation targets from the mention markup in its comment:
 * the first `@metric` or `@reply` mention, or the whole entity when there is
 * none.
 *
 * `entityLevelTarget` is required because the fallback differs per parent --
 * `trace` for a trace, `test_result` for a result. Defaulting it to
 * test_result would stamp a whole-trace annotation with a target the trace
 * override never dispatches on, so it would apply no override at all.
 */
export function inferAnnotationTarget(
  text: string,
  entityLevelTarget: AnnotationTargetType
): InferredTarget {
  const mentionRegex =
    /@\[([^\]]+)\]\(((?:metric|reply|turn):[^)]*(?:\([^)]*\))*[^)]*)\)/g;
  let match;

  while ((match = mentionRegex.exec(text)) !== null) {
    const display = match[1];
    const fullId = match[2];
    const type = fullId.split(':')[0];

    if (type === ANNOTATION_TARGET_TYPES.METRIC) {
      return { type: ANNOTATION_TARGET_TYPES.METRIC, reference: display };
    }
    if (type === ANNOTATION_TARGET_TYPES.REPLY || type === 'turn') {
      return { type: ANNOTATION_TARGET_TYPES.REPLY, reference: display };
    }
  }

  return { type: entityLevelTarget, reference: null };
}

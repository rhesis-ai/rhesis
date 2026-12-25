'use client';

import React, { useState, useEffect, useMemo } from 'react';
import {
  Box,
  CircularProgress,
  Divider,
  FormControl,
  FormControlLabel,
  FormLabel,
  List,
  ListItem,
  ListItemText,
  Radio,
  RadioGroup,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import SubsectionHeader from '@/components/common/SubsectionHeader';
import BaseFreesoloAutocomplete, {
  AutocompleteOption,
} from '@/components/common/BaseFreesoloAutocomplete';
import BaseDrawer, {
  filterUniqueValidOptions,
} from '@/components/common/BaseDrawer';
import {
  type LabelField,
  missingLabels,
} from '@/app/(protected)/tests/new-manual/components/manual-rows';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { EntityType } from '@/types/entity-type';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  type ConversationMessage,
  TEST_ORIGIN,
} from '@/utils/api-client/interfaces/tests';
import {
  KEEP_AS,
  type KeepAs,
  exchangesOfChat,
  specFromConversation,
} from '@/utils/spec-from-conversation';
import { specProblems } from '@/utils/test-spec';

// Saving never invents a requirement: it's suggested only from the project's own.
const OPTIONAL_LABELS: ReadonlySet<LabelField> = new Set(['requirement']);

const DRAWER_COPY = {
  CHOSEN: 'The chosen messages',
  KEEP_AS: 'Keep the messages as',
  KEEP_AS_GIVEN: 'History, then check the last reply',
  KEEP_AS_GIVEN_HINT:
    'Earlier messages and their replies are written into the test as history; only the last message is sent. Needs an endpoint that takes the message history.',
  KEEP_AS_WRITTEN: 'Send every message again',
  KEEP_AS_WRITTEN_HINT:
    'Each user message is sent in order; the last reply becomes the expected response.',
  SIMULATION_SWITCH: 'Then Penelope carries on as the user, toward a goal',
} as const;

interface CreateTestFromConversationDrawerProps {
  open: boolean;
  onClose: () => void;
  /** The chosen messages, user and assistant, in order. */
  messages: ConversationMessage[];
  /** The endpoint the conversation ran on. */
  endpointId?: string;
  /** How earlier messages are kept at first; sent again unless the source kept them as history. */
  initialKeepAs?: KeepAs;
  /** Called after the test is successfully created */
  onSuccess?: () => void;
}

const KEEP_AS_OPTIONS: { value: KeepAs; label: string; hint: string }[] = [
  {
    value: KEEP_AS.WRITTEN,
    label: DRAWER_COPY.KEEP_AS_WRITTEN,
    hint: DRAWER_COPY.KEEP_AS_WRITTEN_HINT,
  },
  {
    value: KEEP_AS.GIVEN,
    label: DRAWER_COPY.KEEP_AS_GIVEN,
    hint: DRAWER_COPY.KEEP_AS_GIVEN_HINT,
  },
];

function textOf(value: AutocompleteOption | string | null): string {
  if (value === null) return '';
  if (typeof value === 'string') return value;
  if ('inputValue' in value && value.inputValue) return value.inputValue;
  return value.name;
}

/** Saves the chosen messages of a conversation as a test, optionally with a simulation. */
export default function CreateTestFromConversationDrawer({
  open,
  onClose,
  messages,
  endpointId,
  initialKeepAs = KEEP_AS.WRITTEN,
  onSuccess,
}: CreateTestFromConversationDrawerProps) {
  const turns = useMemo(() => exchangesOfChat(messages), [messages]);
  const [extracting, setExtracting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();
  const [labels, setLabels] = useState<Record<LabelField, string>>({
    requirement: '',
    topic: '',
  });
  // History needs an endpoint that takes it, so sending every message is the safe default.
  const [keepAs, setKeepAs] = useState<KeepAs>(initialKeepAs);
  const [goal, setGoal] = useState('');
  const [simulate, setSimulate] = useState(false);
  const [options, setOptions] = useState<
    Record<LabelField, AutocompleteOption[]>
  >({ requirement: [], topic: [] });

  useEffect(() => {
    if (!open) return;
    const factory = new ApiClientFactory();
    const byName = { sort_by: 'name', sort_order: 'asc' as const };
    Promise.all([
      factory.getRequirementClient().getRequirements(byName),
      factory
        .getTopicClient()
        .getTopics({ ...byName, entity_type: EntityType.TEST }),
    ])
      .then(([requirement, topic]) =>
        setOptions({
          requirement: filterUniqueValidOptions(requirement),
          topic: filterUniqueValidOptions(topic),
        })
      )
      .catch(err => console.error('Failed to load options:', err));
  }, [open]);

  // Suggests the labels and a goal from the conversation.
  useEffect(() => {
    if (!open || messages.length === 0) return;
    setExtracting(true);
    setError(undefined);
    new ApiClientFactory()
      .getTestsClient()
      .extractTestFromConversation({ messages, endpoint_id: endpointId })
      .then(extraction => {
        setLabels({
          requirement: extraction.requirement || '',
          topic: extraction.topic || '',
        });
        const suggested = extraction.simulation?.goal;
        if (typeof suggested === 'string') setGoal(suggested);
      })
      .catch(err =>
        setError(
          err instanceof Error ? err.message : 'Failed to extract test metadata'
        )
      )
      .finally(() => setExtracting(false));
  }, [open, messages, endpointId]);

  const spec = specFromConversation(turns, { keepAs, goal, simulate });

  const handleSave = async () => {
    setSaving(true);
    setError(undefined);
    try {
      const missing = missingLabels(labels).filter(
        field => !OPTIONAL_LABELS.has(field)
      );
      if (missing.length) throw new Error(`Add a ${missing.join(', ')}`);
      const problems = specProblems(spec);
      if (problems.length) throw new Error(problems.join('; '));
      const response = await new ApiClientFactory()
        .getTestsClient()
        .createTestsBulk({
          tests: [
            {
              ...spec,
              topic: labels.topic,
              requirement: labels.requirement || undefined,
              origin: TEST_ORIGIN.TRACE,
            },
          ],
        });
      if (!response.success) throw new Error(response.message);
      onSuccess?.();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create test');
    } finally {
      setSaving(false);
    }
  };

  const labelField = (field: LabelField, label: string) => (
    <BaseFreesoloAutocomplete
      options={options[field]}
      value={
        options[field].find(
          o => o.name.toLowerCase() === labels[field].toLowerCase()
        )?.id ?? labels[field]
      }
      onChange={value =>
        setLabels(prev => ({ ...prev, [field]: textOf(value) }))
      }
      label={label}
      required={!OPTIONAL_LABELS.has(field)}
    />
  );

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title="Save as test"
      loading={saving}
      error={error}
      onSave={extracting ? undefined : handleSave}
      saveDisabled={extracting}
      saveButtonText="Create Test"
    >
      {extracting ? (
        <Box
          role="status"
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            py: 8,
            gap: 2,
          }}
        >
          <CircularProgress aria-hidden />
          <Typography variant="body2" color="text.secondary">
            Analyzing conversation...
          </Typography>
        </Box>
      ) : (
        <Stack spacing={3}>
          <SubsectionHeader headline="Test Details" />
          {labelField('requirement', 'Requirement')}
          {labelField('topic', 'Topic')}

          <Divider />
          <SubsectionHeader headline={SPEC_COPY.MESSAGES} />
          <List dense aria-label={DRAWER_COPY.CHOSEN}>
            {turns.map((turn, i) => (
              // Display only; the messages never reorder here.
              // eslint-disable-next-line react/no-array-index-key
              <ListItem key={i} disableGutters>
                <ListItemText
                  primary={`${SPEC_COPY.MESSAGE(i)}: ${turn.input}`}
                  secondary={turn.reply ?? undefined}
                />
              </ListItem>
            ))}
          </List>
          {turns.length > 1 && (
            <FormControl>
              <FormLabel id="keep-as-label">{DRAWER_COPY.KEEP_AS}</FormLabel>
              <RadioGroup
                aria-labelledby="keep-as-label"
                value={keepAs}
                onChange={e => setKeepAs(e.target.value as KeepAs)}
              >
                {KEEP_AS_OPTIONS.map(option => (
                  <FormControlLabel
                    key={option.value}
                    value={option.value}
                    control={<Radio />}
                    label={
                      <>
                        <Typography variant="body2">{option.label}</Typography>
                        <Typography variant="caption" color="text.secondary">
                          {option.hint}
                        </Typography>
                      </>
                    }
                  />
                ))}
              </RadioGroup>
            </FormControl>
          )}
          <FormControlLabel
            control={
              <Switch
                checked={simulate}
                onChange={e => setSimulate(e.target.checked)}
              />
            }
            label={`${SPEC_COPY.SIMULATION}: ${DRAWER_COPY.SIMULATION_SWITCH}`}
          />
          {simulate && (
            <TextField
              label={SPEC_COPY.GOAL}
              value={goal}
              onChange={e => setGoal(e.target.value)}
              helperText={SPEC_COPY.GOAL_HINT}
              required
              multiline
              rows={3}
            />
          )}
        </Stack>
      )}
    </BaseDrawer>
  );
}

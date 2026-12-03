'use client';

import React, { useState, useEffect, useCallback, useMemo } from 'react';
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
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { EntityType } from '@/types/entity-type';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import {
  KEEP_AS,
  type KeepAs,
  specFromConversation,
  turnsOf,
} from '@/utils/spec-from-conversation';
import { specProblems } from '@/utils/test-spec';

interface CreateTestFromConversationDrawerProps {
  open: boolean;
  onClose: () => void;
  /** The chosen turns, as user and assistant messages in order. */
  messages: ConversationMessage[];
  /** The endpoint the conversation ran on. */
  endpointId?: string;
  /** Called after the test is successfully created */
  onSuccess?: () => void;
}

type LabelField = 'requirement' | 'topic' | 'category';

const KEEP_AS_OPTIONS: { value: KeepAs; label: string; hint: string }[] = [
  {
    value: KEEP_AS.GIVEN,
    label: 'Given history, then check the last reply',
    hint: 'Earlier turns are handed to the endpoint as history; only the last is sent. Needs an endpoint that takes the message history.',
  },
  {
    value: KEEP_AS.WRITTEN,
    label: 'Send every turn again',
    hint: 'Each turn is sent in order; the last reply becomes the expected response.',
  },
];

function textOf(value: AutocompleteOption | string | null): string {
  if (value === null) return '';
  if (typeof value === 'string') return value;
  if ('inputValue' in value && value.inputValue) return value.inputValue;
  return value.name;
}

/** Saves the chosen turns of a conversation as a test, optionally with a goal to simulate. */
export default function CreateTestFromConversationDrawer({
  open,
  onClose,
  messages,
  endpointId,
  onSuccess,
}: CreateTestFromConversationDrawerProps) {
  const turns = useMemo(() => turnsOf(messages), [messages]);
  const [extracting, setExtracting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();
  const [labels, setLabels] = useState<Record<LabelField, string>>({
    requirement: '',
    topic: '',
    category: '',
  });
  const [keepAs, setKeepAs] = useState<KeepAs>(
    turns.length > 1 ? KEEP_AS.GIVEN : KEEP_AS.WRITTEN
  );
  const [goal, setGoal] = useState('');
  const [simulate, setSimulate] = useState(false);
  const [options, setOptions] = useState<
    Record<LabelField, AutocompleteOption[]>
  >({ requirement: [], topic: [], category: [] });

  useEffect(() => {
    if (!open) return;
    const factory = new ApiClientFactory();
    const byName = { sort_by: 'name', sort_order: 'asc' as const };
    Promise.all([
      factory.getRequirementClient().getRequirements(byName),
      factory
        .getTopicClient()
        .getTopics({ ...byName, entity_type: EntityType.TEST }),
      factory
        .getCategoryClient()
        .getCategories({ ...byName, entity_type: EntityType.TEST }),
    ])
      .then(([requirement, topic, category]) =>
        setOptions({
          requirement: filterUniqueValidOptions(requirement),
          topic: filterUniqueValidOptions(topic),
          category: filterUniqueValidOptions(category),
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
          category: extraction.category || '',
        });
        const suggested = extraction.test_configuration?.goal;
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

  const handleSave = useCallback(async () => {
    setSaving(true);
    setError(undefined);
    try {
      const missing = (Object.keys(labels) as LabelField[]).filter(
        field => !labels[field].trim()
      );
      if (missing.length) throw new Error(`Add a ${missing.join(', ')}`);
      const problems = specProblems(spec);
      if (problems.length) throw new Error(problems.join('; '));
      const response = await new ApiClientFactory()
        .getTestsClient()
        .createTestsBulk({ tests: [{ ...spec, ...labels }] });
      if (!response.success) throw new Error(response.message);
      onSuccess?.();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create test');
    } finally {
      setSaving(false);
    }
  }, [labels, spec, onSuccess, onClose]);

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
      required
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
          {labelField('category', 'Category')}

          <Divider />
          <SubsectionHeader headline={SPEC_COPY.TITLE} />
          <List dense aria-label="The chosen turns">
            {turns.map((turn, i) => (
              // Display only; the turns never reorder here.
              // eslint-disable-next-line react/no-array-index-key
              <ListItem key={i} disableGutters>
                <ListItemText
                  primary={`${SPEC_COPY.TURN(i)}: ${turn.input}`}
                  secondary={turn.reply ?? undefined}
                />
              </ListItem>
            ))}
          </List>
          {turns.length > 1 && (
            <FormControl>
              <FormLabel id="keep-as-label">Keep the turns as</FormLabel>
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
          <TextField
            label={SPEC_COPY.GOAL}
            value={goal}
            onChange={e => setGoal(e.target.value)}
            helperText={SPEC_COPY.GOAL_HINT}
            multiline
            rows={3}
          />
          <FormControlLabel
            control={
              <Switch
                checked={simulate}
                disabled={!goal.trim()}
                onChange={e => setSimulate(e.target.checked)}
              />
            }
            label={`${SPEC_COPY.SIMULATION}: ${SPEC_COPY.SIMULATION_HINT}`}
          />
        </Stack>
      )}
    </BaseDrawer>
  );
}

'use client';

import * as React from 'react';
import Accordion from '@mui/material/Accordion';
import AccordionDetails from '@mui/material/AccordionDetails';
import AccordionSummary from '@mui/material/AccordionSummary';
import Autocomplete from '@mui/material/Autocomplete';
import Box from '@mui/material/Box';
import InputAdornment from '@mui/material/InputAdornment';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import type { SxProps, Theme } from '@mui/material/styles';
import { AGENT_SPAN_TYPE } from '@/constants/span-types';
import { TARGET_AVAILABILITY_DAYS } from '@/hooks/useMetricTargetBuilder';
import { useEndpointReport } from '@/hooks/useEndpointReport';
import type {
  MetricTargetAggregate,
  ReaderChoice,
} from '@/utils/api-client/interfaces/metric';
import {
  shareProblem,
  TARGET_AGGREGATE,
  type TargetDraft,
} from '@/utils/metric-target-draft';
import { FIELD_COLUMN_SX } from '@/app/(protected)/metrics/components/TargetConditionRow';

const PASS_RULE_LABELS: Record<MetricTargetAggregate, string> = {
  [TARGET_AGGREGATE.ALL]: 'all',
  [TARGET_AGGREGATE.ANY]: 'at least one',
  [TARGET_AGGREGATE.SHARE]: 'at least',
};

/** The pass rule as the Refine row shows it closed. */
export function passRuleValue(draft: TargetDraft): string {
  if (draft.aggregate === TARGET_AGGREGATE.ANY) return 'At least one must pass';
  if (draft.aggregate === TARGET_AGGREGATE.SHARE) {
    return shareProblem(draft)
      ? 'At least a share must pass'
      : `At least ${draft.minSharePercent.trim()}% must pass`;
  }
  return 'All must pass';
}

const codeInputSx: SxProps<Theme> = {
  '& input': { fontFamily: theme => theme.typography.fontFamilyCode },
};

interface RefineRowProps {
  label: string;
  /** The row's value, shown while it is closed and open. */
  value: React.ReactNode;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
  'data-testid'?: string;
}

/** One Refine row: its name and current value on one line, opening in place. */
export function RefineRow({
  label,
  value,
  open,
  onToggle,
  children,
  'data-testid': testId,
}: RefineRowProps) {
  // The summary's id names the region it opens.
  const id = React.useId();
  return (
    <Accordion
      expanded={open}
      onChange={onToggle}
      disableGutters
      elevation={0}
      square
      data-testid={testId}
      sx={{
        bgcolor: 'transparent',
        '&::before': { display: 'none' },
        '& + &': { borderTop: 1, borderColor: 'divider' },
      }}
    >
      <AccordionSummary
        id={`${id}-header`}
        aria-controls={`${id}-content`}
        expandIcon={<ExpandMoreIcon />}
        sx={{ px: 2, '& .MuiAccordionSummary-content': { my: 1.25 } }}
      >
        <Box
          sx={{
            display: 'flex',
            flexDirection: { xs: 'column', sm: 'row' },
            gap: { xs: 0.25, sm: 2 },
            width: '100%',
            minWidth: 0,
          }}
        >
          <Typography
            variant="body2"
            component="span"
            sx={theme => ({
              fontWeight: 'medium',
              flexShrink: 0,
              [theme.breakpoints.up('sm')]: { width: theme.spacing(26) },
            })}
          >
            {label}
          </Typography>
          <Typography
            variant="body2"
            component="span"
            color="text.secondary"
            noWrap
            sx={{ minWidth: 0 }}
          >
            {value}
          </Typography>
        </Box>
      </AccordionSummary>
      <AccordionDetails id={`${id}-content`} sx={{ px: 2, pt: 0, pb: 2 }}>
        {children}
      </AccordionDetails>
    </Accordion>
  );
}

/** "Inside agent": any name can be typed; the agents the traces hold are offered. */
export function AgentField({
  value,
  onChange,
  endpointId,
  catalogueNames,
}: {
  value: string;
  onChange: (value: string) => void;
  /** The endpoint the matches read, whose report names its agents. */
  endpointId: string | null;
  catalogueNames: string[];
}) {
  // The report is read only once the list is opened.
  const [opened, setOpened] = React.useState(false);
  const { data: report } = useEndpointReport(
    endpointId ?? '',
    TARGET_AVAILABILITY_DAYS,
    opened && !!endpointId
  );
  const options = React.useMemo(() => {
    const reported = endpointId
      ? (report?.kinds.find(k => k.kind === AGENT_SPAN_TYPE)?.names ?? []).map(
          n => n.name
        )
      : [];
    return [...new Set([...reported, ...catalogueNames])];
  }, [endpointId, report, catalogueNames]);
  return (
    <Box sx={FIELD_COLUMN_SX}>
      <Autocomplete
        freeSolo
        size="small"
        options={options}
        inputValue={value}
        onInputChange={(_e, text) => onChange(text)}
        onOpen={() => setOpened(true)}
        renderInput={params => (
          <TextField
            {...params}
            label="Agent"
            placeholder="Any agent"
            helperText="Only spans under the agent with this name, at any depth."
            slotProps={{
              inputLabel: { ...params.InputLabelProps, shrink: true },
            }}
            sx={codeInputSx}
          />
        )}
      />
    </Box>
  );
}

/** A `read` field: the API's readers, then the kind's attribute keys; any key or event can be typed. */
function ReadField({
  label,
  placeholder,
  value,
  onChange,
  readers,
  keys,
}: {
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  readers: ReaderChoice[];
  keys: string[];
}) {
  const options = React.useMemo(
    () => [...readers.map(r => r.reader), ...keys],
    [readers, keys]
  );
  const readerLabels = React.useMemo(
    () => new Map(readers.map(r => [r.reader, r.label])),
    [readers]
  );
  return (
    <Autocomplete
      freeSolo
      size="small"
      options={options}
      inputValue={value}
      onInputChange={(_e, text) => onChange(text)}
      renderOption={(props, option) => {
        const { key, ...rest } = props;
        return (
          <Box
            component="li"
            key={key}
            {...rest}
            sx={{ display: 'flex', gap: 2 }}
          >
            <Typography
              variant="body2"
              sx={{
                flex: 1,
                fontFamily: theme => theme.typography.fontFamilyCode,
              }}
            >
              {option}
            </Typography>
            {readerLabels.has(option) && (
              <Typography variant="caption" color="text.secondary">
                {readerLabels.get(option)}
              </Typography>
            )}
          </Box>
        );
      }}
      renderInput={params => (
        <TextField
          {...params}
          label={label}
          placeholder={placeholder}
          slotProps={{
            inputLabel: { ...params.InputLabelProps, shrink: true },
          }}
          sx={codeInputSx}
        />
      )}
    />
  );
}

/** What the metric reads as input and output: its own unless a reader, key or event is named. */
export function ReadFields({
  draft,
  onChange,
  readers,
  keys,
  unitOne,
  eventPrefix,
}: {
  draft: TargetDraft;
  onChange: (patch: Partial<TargetDraft>) => void;
  readers: ReaderChoice[];
  keys: string[];
  unitOne: string;
  eventPrefix?: string;
}) {
  return (
    <>
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
          gap: 2,
        }}
      >
        <ReadField
          label="As input"
          placeholder={`The ${unitOne}'s own input`}
          value={draft.readInput}
          onChange={readInput => onChange({ readInput })}
          readers={readers}
          keys={keys}
        />
        <ReadField
          label="As output"
          placeholder={`The ${unitOne}'s own output`}
          value={draft.readOutput}
          onChange={readOutput => onChange({ readOutput })}
          readers={readers}
          keys={keys}
        />
      </Box>
      <Typography
        variant="caption"
        color="text.secondary"
        component="p"
        sx={{ mt: 1 }}
      >
        Or an attribute key
        {eventPrefix ? `, or ${eventPrefix}<name> for an event` : ''}.
      </Typography>
    </>
  );
}

/** "The metric passes when all / at least one / at least N% of the matching units pass." */
export function PassRuleFields({
  draft,
  onChange,
  unitMany,
  shareError,
}: {
  draft: TargetDraft;
  onChange: (patch: Partial<TargetDraft>) => void;
  unitMany: string;
  shareError: string | null;
}) {
  return (
    <Box
      role="group"
      aria-label="Pass rule"
      sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}
    >
      <Typography variant="body2">The metric passes when</Typography>
      <TextField
        select
        size="small"
        value={draft.aggregate}
        onChange={e =>
          onChange({ aggregate: e.target.value as MetricTargetAggregate })
        }
        slotProps={{
          select: { inputProps: { 'aria-label': 'How many must pass' } },
        }}
      >
        {Object.values(TARGET_AGGREGATE).map(aggregate => (
          <MenuItem key={aggregate} value={aggregate}>
            {PASS_RULE_LABELS[aggregate]}
          </MenuItem>
        ))}
      </TextField>
      {draft.aggregate === TARGET_AGGREGATE.SHARE && (
        <TextField
          size="small"
          value={draft.minSharePercent}
          onChange={e => onChange({ minSharePercent: e.target.value })}
          error={!!shareError}
          helperText={shareError ?? undefined}
          sx={{ width: theme => theme.spacing(12) }}
          slotProps={{
            htmlInput: {
              inputMode: 'decimal',
              'aria-label': 'Share that must pass, in percent',
            },
            input: {
              endAdornment: <InputAdornment position="end">%</InputAdornment>,
            },
          }}
        />
      )}
      <Typography variant="body2">of the matching {unitMany} pass.</Typography>
    </Box>
  );
}

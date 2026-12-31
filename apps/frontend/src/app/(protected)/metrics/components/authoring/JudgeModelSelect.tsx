'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import CircularProgress from '@mui/material/CircularProgress';
import FormControl from '@mui/material/FormControl';
import InputLabel from '@mui/material/InputLabel';
import MenuItem from '@mui/material/MenuItem';
import Select from '@mui/material/Select';
import Typography from '@mui/material/Typography';
import { DEFAULT_MODEL_HINT } from '@/constants/model-types';
import { useDefaultModelLabel } from '@/contexts/FeaturesContext';
import type { Model } from '@/utils/api-client/interfaces/model';
import {
  canJudgeScoreType,
  isEmbeddingModel,
} from '@/utils/model-capabilities';
import { MODEL_COPY } from '@/app/(protected)/metrics/components/authoring/strings';

interface JudgeModelSelectProps {
  /** The model's id, or '' for the default model. */
  value: string;
  onChange: (modelId: string) => void;
  models: Model[];
  label: string;
  isLoading?: boolean;
  /** Disables the models that can't judge this score type, when it can't be changed here. */
  scoreType?: string;
}

function ModelOption({ title, hint }: { title: string; hint?: string | null }) {
  return (
    <Box>
      <Typography variant="subtitle2">{title}</Typography>
      <Typography variant="caption" color="text.secondary" display="block">
        {hint}
      </Typography>
    </Box>
  );
}

/** The model that judges a metric, or the default model. */
export default function JudgeModelSelect({
  value,
  onChange,
  models,
  label,
  isLoading = false,
  scoreType,
}: JudgeModelSelectProps) {
  const labelId = React.useId();
  const defaultLabel = useDefaultModelLabel('evaluation');
  const judgeModels = React.useMemo(
    () => models.filter(model => !isEmbeddingModel(model)),
    [models]
  );

  return (
    <FormControl fullWidth>
      <InputLabel id={labelId} shrink>
        {label}
      </InputLabel>
      <Select
        labelId={labelId}
        value={value}
        label={label}
        notched
        displayEmpty
        renderValue={id =>
          models.find(model => model.id === id)?.name ?? defaultLabel
        }
        onChange={e => onChange(e.target.value)}
      >
        <MenuItem value="">
          <ModelOption title={defaultLabel} hint={DEFAULT_MODEL_HINT} />
        </MenuItem>
        {isLoading ? (
          <MenuItem disabled>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <CircularProgress size={20} />
              <Typography>{MODEL_COPY.LOADING}</Typography>
            </Box>
          </MenuItem>
        ) : judgeModels.length === 0 ? (
          <MenuItem disabled>
            <Typography>{MODEL_COPY.NONE}</Typography>
          </MenuItem>
        ) : (
          judgeModels.map(model => {
            const canJudge = !scoreType || canJudgeScoreType(model, scoreType);
            return (
              <MenuItem key={model.id} value={model.id} disabled={!canJudge}>
                <ModelOption
                  title={model.name}
                  hint={
                    canJudge ? model.description : MODEL_COPY.CATEGORICAL_ONLY
                  }
                />
              </MenuItem>
            );
          })
        )}
      </Select>
    </FormControl>
  );
}

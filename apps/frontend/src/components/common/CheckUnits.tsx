'use client';

import React, { useId, useState } from 'react';
import { Box, Collapse, Link, Typography } from '@mui/material';
import { ChevronRightIcon } from '@/components/icons';
import ResultVerdictIcon from '@/components/common/ResultVerdictIcon';
import { RESULT_VERDICT } from '@/constants/metric-results';
import {
  measuredText,
  scoreValueText,
  unitCapNote,
  unitTally,
  type ResultCheck,
  type UnitCheck,
} from '@/utils/result-checks';

interface CheckUnitsProps {
  check: ResultCheck;
  /** The target's plural noun, for results stored before they carried their own. */
  unitLabel?: string | null;
  /** Opens the trace on a unit's span; without it, or a unit's trace, names are plain text. */
  onOpenUnit?: (unit: UnitCheck) => void;
}

function UnitRow({
  unit,
  onOpenUnit,
}: {
  unit: UnitCheck;
  onOpenUnit?: (unit: UnitCheck) => void;
}) {
  const score = scoreValueText(unit.score);
  const measured = measuredText(unit.measured, unit.expected);
  const details = [
    unit.agent && `in ${unit.agent}`,
    measured ?? (score && `Score ${score}`),
  ].filter(Boolean);
  const notApplicable = unit.verdict === RESULT_VERDICT.NOT_APPLICABLE;
  return (
    <Box component="li" sx={{ display: 'flex', gap: 1, py: 0.25 }}>
      <Box sx={{ mt: 0.25 }}>
        <ResultVerdictIcon verdict={unit.verdict} />
      </Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Box
          sx={{
            display: 'flex',
            alignItems: 'baseline',
            flexWrap: 'wrap',
            gap: 1,
          }}
        >
          {onOpenUnit && unit.spanId && unit.traceId ? (
            <Link
              component="button"
              type="button"
              variant="body2"
              underline="hover"
              onClick={() => onOpenUnit(unit)}
              aria-label={`Open span ${unit.name}`}
              sx={{ textAlign: 'left', wordBreak: 'break-word' }}
            >
              {unit.name}
            </Link>
          ) : (
            <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
              {unit.name}
            </Typography>
          )}
          {details.length > 0 && (
            <Typography
              variant="caption"
              color="text.secondary"
              sx={theme => ({ fontFamily: theme.typography.fontFamilyCode })}
            >
              {details.join(' · ')}
            </Typography>
          )}
        </Box>
        {unit.reason && (
          <Typography
            variant="caption"
            component="p"
            color={notApplicable ? 'text.secondary' : 'text.primary'}
            sx={{ mt: 0.25, wordBreak: 'break-word' }}
          >
            {unit.reason}
          </Typography>
        )}
      </Box>
    </Box>
  );
}

/**
 * "3 of 4 retrievals passed" under a per-unit check, opening to one row per span or turn
 * the metric judged. Each row links to its span when the caller can open the trace.
 */
export default function CheckUnits({
  check,
  unitLabel,
  onOpenUnit,
}: CheckUnitsProps) {
  const listId = useId();
  // A failed check opens on its units, since that is where the failure is.
  const [open, setOpen] = useState(check.passed === false);
  const tally = unitTally(check, unitLabel);
  if (!tally || !check.units) return null;
  const capNote = unitCapNote(check);
  return (
    <Box sx={{ mt: 0.5 }}>
      <Box
        component="button"
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(o => !o)}
        sx={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.25,
          p: 0,
          border: 0,
          bgcolor: 'transparent',
          font: 'inherit',
          cursor: 'pointer',
          color: 'text.secondary',
          typography: 'caption',
        }}
      >
        <ChevronRightIcon
          sx={{
            fontSize: theme => theme.spacing(2),
            transform: open ? 'rotate(90deg)' : 'none',
            transition: 'transform 0.15s',
          }}
        />
        {tally}
      </Box>
      <Collapse in={open} timeout="auto">
        <Box id={listId}>
          <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, pl: 2 }}>
            {check.units.map(unit => (
              <UnitRow key={unit.key} unit={unit} onOpenUnit={onOpenUnit} />
            ))}
          </Box>
          {capNote && (
            <Typography
              variant="caption"
              component="p"
              color="text.secondary"
              sx={{ pl: 2, mt: 0.25 }}
            >
              {capNote}
            </Typography>
          )}
        </Box>
      </Collapse>
    </Box>
  );
}

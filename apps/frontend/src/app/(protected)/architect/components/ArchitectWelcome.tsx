'use client';

import React, { useEffect, useState, useRef } from 'react';
import {
  Box,
  TextField,
  IconButton,
  Typography,
  Chip,
  InputAdornment,
} from '@mui/material';
import SendIcon from '@mui/icons-material/Send';
import ShieldOutlinedIcon from '@mui/icons-material/ShieldOutlined';
import BugReportOutlinedIcon from '@mui/icons-material/BugReportOutlined';
import FactCheckOutlinedIcon from '@mui/icons-material/FactCheckOutlined';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { useProjectNeedsEndpoint } from '@/hooks/useProjectNeedsEndpoint';
import { isImeComposing } from '@/utils/keyboard';
import ArchitectHelpSection from './ArchitectHelpSection';

const SUGGESTED_PROMPTS = [
  {
    label: 'Safety & fairness tests',
    prompt: 'I need safety and fairness tests for my LLM application',
    icon: ShieldOutlinedIcon,
  },
  {
    label: 'Test for vulnerabilities',
    prompt: 'Help me test for prompt injection vulnerabilities',
    icon: BugReportOutlinedIcon,
  },
  {
    label: 'RAG test suite',
    prompt: 'Create a comprehensive test suite for a RAG pipeline',
    icon: FactCheckOutlinedIcon,
  },
];

interface ArchitectWelcomeProps {
  onSubmit: (message: string) => void;
}

export default function ArchitectWelcome({ onSubmit }: ArchitectWelcomeProps) {
  const canCreate = useCan(Capability.Architect.CREATE);
  const { needsEndpoint } = useProjectNeedsEndpoint();
  const [inputValue, setInputValue] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const inputDisabled = isSubmitting || !canCreate;
  const showConnectCopy = needsEndpoint;

  // Not `autoFocus`: on a full page load the browser focuses the server HTML
  // before hydration, MUI never sees the focus event, and the focus border
  // stays off.
  useEffect(() => {
    if (canCreate) inputRef.current?.focus();
  }, [canCreate]);

  const handleSubmit = () => {
    const trimmed = inputValue.trim();
    if (!trimmed || inputDisabled) return;
    setIsSubmitting(true);
    onSubmit(trimmed);
  };

  const handleSuggestedPrompt = (prompt: string) => {
    if (inputDisabled) return;
    setIsSubmitting(true);
    onSubmit(prompt);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !isImeComposing(e)) {
      e.preventDefault();
      handleSubmit();
    }
  };

  return (
    <Box
      sx={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        overflowY: 'auto',
        p: 4,
      }}
    >
      {/* The input keeps its own vertical centre whether or not the help
          articles sit below it: `flexGrow` claims the leftover space, and the
          `minHeight` reserves most of the viewport for it once the articles
          are there — so they start near the bottom edge and scroll into view. */}
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 3,
          width: '100%',
          flexGrow: 1,
          flexShrink: 0,
          minHeight: needsEndpoint ? '70vh' : 0,
        }}
      >
        <Box
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 3,
            width: '100%',
            maxWidth: theme => theme.spacing(85),
          }}
        >
          <Typography
            variant="h4"
            color="text.secondary"
            sx={{
              fontWeight: theme => theme.typography.fontWeightBold,
              textAlign: 'center',
            }}
          >
            {showConnectCopy
              ? "Let's connect your agent and build your test foundation"
              : 'What would you like to test?'}
          </Typography>

          <TextField
            inputRef={inputRef}
            fullWidth
            multiline
            maxRows={6}
            placeholder={
              !canCreate
                ? 'View-only access — you cannot start new Architect sessions'
                : showConnectCopy
                  ? 'Describe your agent, or paste its API URL or docs...'
                  : 'Describe what you want to test...'
            }
            value={inputValue}
            onChange={e => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={inputDisabled}
            sx={{
              '& .MuiOutlinedInput-root': {
                borderRadius: theme => theme.spacing(3.5),
                py: 1,
                pl: 2,
                pr: 1,
                bgcolor: 'action.hover',
                // Static primary border so the post-hydration useEffect focus
                // only makes the field interactive (cursor), not visually
                // different. Without this the server HTML has a divider-grey
                // 1px border that jumps to a primary 2px border on focus.
                '& fieldset': { borderColor: 'primary.main' },
                '&.Mui-focused fieldset': {
                  borderColor: 'primary.main',
                  borderWidth: 1,
                },
              },
            }}
            slotProps={{
              // MUI's server HTML omits `rows`, so the browser draws its
              // two-row default until the client measures and shrinks it.
              htmlInput: { rows: 1 },
              input: {
                endAdornment: (
                  <InputAdornment position="end">
                    <IconButton
                      aria-label="Send message"
                      onClick={handleSubmit}
                      disabled={!inputValue.trim() || inputDisabled}
                      sx={{
                        bgcolor: 'primary.main',
                        color: 'primary.contrastText',
                        width: theme => theme.spacing(4.5),
                        height: theme => theme.spacing(4.5),
                        '&:hover': { bgcolor: 'primary.dark' },
                        '&:disabled': {
                          bgcolor: 'action.disabledBackground',
                          color: 'action.disabled',
                        },
                      }}
                    >
                      <SendIcon fontSize="small" />
                    </IconButton>
                  </InputAdornment>
                ),
              },
            }}
          />

          {/* Optimistic: chips show on the server render (no async
              dependency) and hide only once the client confirms the project
              has no endpoints. The common case (endpoints exist) never
              changes, so the server HTML matches the final state. */}
          {!needsEndpoint && (
            <Box
              sx={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 1,
                justifyContent: 'center',
              }}
            >
              {SUGGESTED_PROMPTS.map(({ label, prompt, icon: Icon }) => (
                <Chip
                  key={label}
                  icon={<Icon fontSize="small" />}
                  label={label}
                  variant="outlined"
                  onClick={() => handleSuggestedPrompt(prompt)}
                  disabled={inputDisabled}
                  sx={{ cursor: 'pointer' }}
                />
              ))}
            </Box>
          )}
        </Box>
      </Box>

      <ArchitectHelpSection />
    </Box>
  );
}

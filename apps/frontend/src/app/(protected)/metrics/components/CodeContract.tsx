import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Collapse from '@mui/material/Collapse';
import Link from '@mui/material/Link';
import Typography from '@mui/material/Typography';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { CODE_FONT_SIZE } from '@/styles/theme-constants';

export const CODE_METRICS_DOCS =
  'https://docs.rhesis.ai/docs/metrics/code-metrics';

const RECEIVES = [
  ['input', 'What your application was asked, as text.'],
  ['output', 'What it answered, as text.'],
  [
    'trace',
    'What happened on the way. It has context (the retrieved texts), tool_calls (each with name, arguments and output), messages, metadata and spans.',
  ],
  [
    'expectations',
    'What the test expects, such as response, goal and tool_calls. Everything in it is None outside a test.',
  ],
] as const;

const RETURNS = [
  ['return True', 'The result passed. False means it failed.'],
  [
    `return {
    "score": True,
    "reason": "All 5 links work",
    "details": {"links": 5},
}`,
    'The same, with an explanation. The reason is text and the details are a dict. Both are optional. The reason is shown with the result, and Try it shows the details too.',
  ],
] as const;

/** What the sandbox has besides the standard library, by import name. */
const PACKAGES = [
  'bs4',
  'dateutil',
  'deepdiff',
  'fastjsonschema',
  'jmespath',
  'jsonpath_ng',
  'markdown_it',
  'sqlglot',
];

function Terms({
  rows,
}: {
  rows: readonly (readonly [code: string, meaning: string])[];
}) {
  return (
    <Box
      component="dl"
      sx={{
        m: 0,
        display: 'grid',
        gridTemplateColumns: { xs: '1fr', sm: 'max-content 1fr' },
        columnGap: 3,
        rowGap: 1,
      }}
    >
      {rows.map(([code, meaning]) => (
        <Box key={code} sx={{ display: 'contents' }}>
          <Typography
            component="dt"
            sx={{
              fontFamily: theme => theme.typography.fontFamilyCode,
              fontSize: CODE_FONT_SIZE,
              whiteSpace: 'pre-wrap',
            }}
          >
            {code}
          </Typography>
          <Typography component="dd" variant="body2" sx={{ m: 0 }}>
            {meaning}
          </Typography>
        </Box>
      ))}
    </Box>
  );
}

function Part({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <Box>
      <Typography variant="subtitle2" component="h4" sx={{ mb: 1 }}>
        {title}
      </Typography>
      {children}
    </Box>
  );
}

/** What the function must do in one line, and on request all it can take, return and use. */
export default function CodeContract({ action }: { action?: React.ReactNode }) {
  const [open, setOpen] = React.useState(false);
  const detailsId = React.useId();
  return (
    <Box sx={{ mb: 2 }}>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 2,
          mb: 1,
        }}
      >
        <Typography variant="subtitle1" component="h3">
          Your function
        </Typography>
        {action}
      </Box>
      <Typography variant="body2">
        Write a function called <code>evaluate</code> that returns True when the
        result passes and False when it fails.
      </Typography>
      <Button
        type="button"
        size="small"
        aria-expanded={open}
        aria-controls={detailsId}
        endIcon={open ? <ExpandLessIcon /> : <ExpandMoreIcon />}
        onClick={() => setOpen(!open)}
      >
        What it receives, returns and can import
      </Button>
      <Collapse in={open} id={detailsId}>
        <Box
          sx={{ pt: 1, display: 'flex', flexDirection: 'column', gap: 3 }}
          data-testid="code-contract"
        >
          <Part title="What it receives">
            <Typography variant="body2" sx={{ mb: 1 }}>
              Name only the parameters you need. Any value can be None.
            </Typography>
            <Terms rows={RECEIVES} />
          </Part>
          <Part title="What it returns">
            <Terms rows={RETURNS} />
            <Typography variant="body2" sx={{ mt: 1 }}>
              To check a number, compare it in the code, such as{' '}
              <code>return similarity &gt;= 0.8</code>.
            </Typography>
          </Part>
          <Part title="What it can import">
            <Typography variant="body2">
              The Python standard library, and{' '}
              {PACKAGES.map((name, i) => (
                <React.Fragment key={name}>
                  {i > 0 && (i < PACKAGES.length - 1 ? ', ' : ' and ')}
                  <code>{name}</code>
                </React.Fragment>
              ))}
              . Other packages can&apos;t be installed.
            </Typography>
          </Part>
          <Part title="Limits">
            <Typography variant="body2">
              The code runs in a sandbox and has 5 seconds for each result. It
              can&apos;t use the network, files, environment variables, threads
              or other processes.
            </Typography>
          </Part>
          <Link
            href={CODE_METRICS_DOCS}
            target="_blank"
            rel="noopener"
            variant="body2"
          >
            Every field and an example in the docs
          </Link>
        </Box>
      </Collapse>
    </Box>
  );
}

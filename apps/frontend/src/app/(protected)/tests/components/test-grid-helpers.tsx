import { Typography } from '@mui/material';
import type { GridRenderCellParams, GridValueGetter } from '@mui/x-data-grid';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { askOf } from '@/utils/test-spec';

export function getTestDisplayContent(test: TestDetail): string {
  return askOf(specOfTest(test));
}

export const getTestContentValue: GridValueGetter<TestDetail, string> = (
  _value,
  row
) => getTestDisplayContent(row);

export const renderTestContentCell = (
  params: GridRenderCellParams<TestDetail>
) => {
  const content = getTestDisplayContent(params.row);

  if (!content) return null;

  return (
    <Typography
      variant="body2"
      title={content}
      sx={{
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
      }}
    >
      {content}
    </Typography>
  );
};

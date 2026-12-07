import { Typography } from '@mui/material';
import type {
  GridColDef,
  GridRenderCellParams,
  GridValueGetter,
} from '@mui/x-data-grid';
import GridBadge from '@/components/common/GridBadge';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { facetLabel } from '@/constants/test-facets';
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

/** The "Runs as" column: Scripted or Simulated. Grids add their own width. */
export const facetColumn: GridColDef<TestDetail, string> = {
  field: 'facet',
  headerName: SPEC_COPY.RUNS_AS,
  sortable: false,
  filterable: false,
  valueGetter: (_value, row) => facetLabel(specOfTest(row)),
  renderCell: params => <GridBadge label={params.value ?? ''} />,
};

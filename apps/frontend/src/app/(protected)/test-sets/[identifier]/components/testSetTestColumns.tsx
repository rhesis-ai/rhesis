import { Box } from '@mui/material';
import type { GridColDef } from '@mui/x-data-grid';
import GridBadge from '@/components/common/GridBadge';
import TagLabel from '@/components/common/Tag';
import {
  facetColumn,
  getTestContentValue,
  renderTestContentCell,
} from '@/app/(protected)/tests/components/test-grid-helpers';
import type { Tag } from '@/utils/api-client/interfaces/tag';
import { formatTopic } from '@/utils/topic-path';

export const TEST_SET_TEST_COLUMNS: GridColDef[] = [
  {
    field: 'prompt.content',
    headerName: 'Test',
    flex: 3,
    minWidth: 200,
    valueGetter: getTestContentValue,
    renderCell: renderTestContentCell,
  },
  {
    field: 'requirement.name',
    headerName: 'Requirement',
    flex: 1,
    minWidth: 120,
    valueGetter: (_value, row) => row.requirement?.name || '',
    renderCell: params => {
      const requirementName = params.row.requirement?.name;
      if (!requirementName) return null;
      return <GridBadge label={requirementName} />;
    },
  },
  {
    field: 'topic.name',
    headerName: 'Topic',
    flex: 1,
    minWidth: 120,
    valueGetter: (_value, row) => formatTopic(row.topic),
    renderCell: params => {
      const topicName = formatTopic(params.row.topic);
      if (!topicName) return null;
      return <GridBadge label={topicName} />;
    },
  },
  { ...facetColumn, flex: 1, minWidth: 120 } as GridColDef,
  {
    field: 'tags',
    headerName: 'Tags',
    flex: 1.5,
    minWidth: 140,
    sortable: false,
    renderCell: params => {
      const test = params.row;
      if (!test.tags || test.tags.length === 0) {
        return null;
      }

      const validTags = test.tags.filter(
        (tag: Tag) => tag && tag.id && tag.name
      );

      return (
        <Box
          sx={{
            display: 'flex',
            gap: 0.5,
            flexWrap: 'nowrap',
            overflow: 'hidden',
          }}
        >
          {validTags.slice(0, 2).map((tag: Tag) => (
            <TagLabel key={tag.id} label={tag.name} />
          ))}
          {validTags.length > 2 && (
            <TagLabel label={`+${validTags.length - 2}`} />
          )}
        </Box>
      );
    },
  },
];

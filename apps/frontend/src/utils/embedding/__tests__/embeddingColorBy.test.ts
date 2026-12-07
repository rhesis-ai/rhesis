import type { UUID } from 'crypto';
import { lightTheme } from '@/styles/theme';
import {
  buildEmbeddingChartColorConfig,
  getEmbeddingChartColors,
  UNASSIGNED_COLOR_LABEL,
} from '../embeddingColorBy';
import type { Scatter2DGraph } from '@/utils/api-client/interfaces/embedding';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const uuid = (n: number) =>
  `00000000-0000-0000-0000-${String(n).padStart(12, '0')}` as UUID;

const sampleGraph: Scatter2DGraph = {
  computed_at: '2026-01-01T00:00:00Z',
  clusters: [
    { cluster_index: 0, label: 'Safety' },
    { cluster_index: 1, label: 'Finance' },
  ],
  points: [
    {
      entity_id: uuid(1),
      cluster_index: 0,
      searchable_text: 'one',
      x: 0,
      y: 0,
    },
    {
      entity_id: uuid(2),
      cluster_index: 0,
      searchable_text: 'two',
      x: 1,
      y: 0,
    },
    {
      entity_id: uuid(3),
      cluster_index: 1,
      searchable_text: 'three',
      x: 5,
      y: 5,
    },
  ],
};

const sampleTests: TestDetail[] = [
  {
    id: uuid(1),
    created_at: '',
    updated_at: '',
    requirement: { id: uuid(101), name: 'Helpful' },
    topic: {
      id: uuid(301),
      name: 'Support › Refunds',
      levels: ['Support', 'Refunds'],
    },
  },
  {
    id: uuid(2),
    created_at: '',
    updated_at: '',
    requirement: { id: uuid(101), name: 'Helpful' },
    topic: {
      id: uuid(302),
      name: 'Billing › Invoices',
      levels: ['Billing', 'Invoices'],
    },
  },
  {
    id: uuid(3),
    created_at: '',
    updated_at: '',
    requirement: { id: uuid(102), name: 'Strict' },
  },
];

const embeddingColors = getEmbeddingChartColors(lightTheme);

describe('buildEmbeddingChartColorConfig', () => {
  it('returns cluster labels in cluster mode', () => {
    const config = buildEmbeddingChartColorConfig(
      sampleGraph,
      sampleTests,
      'cluster',
      embeddingColors
    );
    expect(config).not.toBeNull();
    expect(config?.labels).toHaveLength(2);
    expect(config?.viewMode).toBe('density');
    expect(config?.legend.some(l => l.label === 'Safety')).toBe(true);
  });

  it('colors by requirement with unassigned bucket', () => {
    const config = buildEmbeddingChartColorConfig(
      sampleGraph,
      sampleTests,
      'requirement',
      embeddingColors
    );
    expect(config).not.toBeNull();
    expect(config?.viewMode).toBe('points');
    expect(config?.labels).toBeNull();
    expect(config?.category.length).toBe(3);
    expect(config?.legend.find(l => l.label === 'Helpful')?.count).toBe(2);
    expect(config?.legend.find(l => l.label === 'Strict')?.count).toBe(1);
  });

  it('colors by category, the first part of the topic path', () => {
    const config = buildEmbeddingChartColorConfig(
      sampleGraph,
      sampleTests,
      'category',
      embeddingColors
    );
    expect(config?.legend.map(l => l.label)).toEqual(
      expect.arrayContaining(['Support', 'Billing'])
    );
  });

  it('assigns unassigned when test metadata is missing', () => {
    const config = buildEmbeddingChartColorConfig(
      sampleGraph,
      [],
      'topic',
      embeddingColors
    );
    expect(config?.category.every(c => c === 0)).toBe(true);
    expect(config?.legend).toEqual([
      {
        label: UNASSIGNED_COLOR_LABEL,
        color: embeddingColors.unassigned,
        count: 3,
      },
    ]);
  });
});

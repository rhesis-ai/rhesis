import type { TestNode, Topic } from '@/utils/api-client/interfaces/explorer';
import { buildTopicTree } from '../ExplorerDetail';

const topic = (path: string) => ({ path, name: path }) as Topic;
const test = (path: string, label: string, model_score: number) =>
  ({ id: `${path}-${label}`, topic: path, label, model_score }) as TestNode;

describe('buildTopicTree', () => {
  it('leaves tests without a verdict out of a topic and its parent', () => {
    const [parent] = buildTopicTree(
      [topic('P'), topic('P/A'), topic('P/B'), topic('P/C')],
      [
        test('P/A', 'pass', 1),
        test('P/A', '', 0),
        test('P/A', '', 0),
        test('P/B', 'fail', 0),
        test('P/C', '', 0),
      ]
    );
    const average = (name: string) =>
      parent.children.find(c => c.path === `P/${name}`)?.avgScore;

    expect(average('A')).toBe(1);
    expect(average('C')).toBeNull();
    expect(parent.avgScore).toBe(0.5);
    expect(parent.totalTestCount).toBe(5);
  });
});

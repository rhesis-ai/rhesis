import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ExplorerRunDialog from '../ExplorerRunDialog';
import type { TestNode, Topic } from '@/utils/api-client/interfaces/explorer';

function node(id: string, topic: string): TestNode {
  return {
    id,
    topic,
    is_topic_marker: false,
    spec: { turns: [{ input: id }] } as TestNode['spec'],
    result: null,
  };
}

function topic(path: string): Topic {
  return {
    path,
    name: path,
    parent_path: null,
    depth: 0,
    display_name: path,
    display_path: path,
    has_direct_tests: true,
    has_subtopics: false,
  } as Topic;
}

const tests = [
  node('a', 'Billing'),
  node('b', 'Billing › Refunds'),
  node('c', 'Other'),
];
const topics = [topic('Billing'), topic('Other')];

function renderDialog(
  overrides: Partial<React.ComponentProps<typeof ExplorerRunDialog>> = {}
) {
  const onRun = jest.fn();
  const view = render(
    <ExplorerRunDialog
      open
      onClose={jest.fn()}
      tests={tests}
      topics={topics}
      selectedTopic="Billing"
      selectedIds={[]}
      endpointLabel="Support › REST"
      submitting={false}
      onRun={onRun}
      {...overrides}
    />
  );
  return { ...view, onRun };
}

describe('ExplorerRunDialog', () => {
  it('runs the picked topic with its subtopics', async () => {
    const { onRun, baseElement } = renderDialog();

    expect(screen.getByRole('status')).toHaveTextContent('2 tests will run.');
    expect(await axe(baseElement)).toHaveNoViolations();
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(onRun).toHaveBeenCalledWith(['a', 'b']);
  });

  it('defaults to the selected rows', () => {
    const { onRun } = renderDialog({ selectedIds: ['c'] });
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(onRun).toHaveBeenCalledWith(['c']);
  });

  it('runs every test', () => {
    const { onRun } = renderDialog({ selectedTopic: null });
    fireEvent.click(screen.getByRole('radio', { name: 'All tests' }));
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(onRun).toHaveBeenCalledWith(['a', 'b', 'c']);
  });

  it('asks for an endpoint before running', async () => {
    const { baseElement } = renderDialog({ endpointLabel: null });
    expect(
      screen.getByText('Choose an endpoint in Explorer settings first.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run' })).toBeDisabled();
    expect(await axe(baseElement)).toHaveNoViolations();
  });
});

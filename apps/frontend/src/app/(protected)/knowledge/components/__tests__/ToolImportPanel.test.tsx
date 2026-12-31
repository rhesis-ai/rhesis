import React from 'react';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import type { Tool } from '@/utils/api-client/interfaces/tool';
import ToolImportPanel, {
  type ToolImportPanelHandle,
  type PanelFooterState,
} from '../ToolImportPanel';

const mockExtractTool = jest.fn();
const mockCreateSource = jest.fn();
const mockNotifications = { show: jest.fn() };
const mockLoadType = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(() => ({
    getServicesClient: () => ({ extractTool: mockExtractTool }),
    getSourcesClient: () => ({ createSourceFromContent: mockCreateSource }),
  })),
}));

// Not loaded yet when the panel opens
jest.mock('@/hooks/useLookups', () => ({
  useTypeLookups: () => ({
    data: undefined,
    refetch: mockLoadType,
  }),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => mockNotifications,
}));

const github = {
  id: 'tool-1',
  name: 'GitHub',
  tool_provider_type: { type_value: 'github' },
} as unknown as Tool;

const good = 'https://github.com/acme/handbook/blob/main/refunds.md';
const bad = 'https://github.com/acme/handbook/blob/main/gone.md';
const file = (title: string) => ({ id: title, title, content: `# ${title}` });

async function importLinks(...links: string[]) {
  const panel = React.createRef<ToolImportPanelHandle>();
  const onClose = jest.fn();
  const onSuccess = jest.fn();
  let footer: PanelFooterState | undefined;
  render(
    <ToolImportPanel
      ref={panel}
      open
      tool={github}
      onClose={onClose}
      onSuccess={onSuccess}
      onFooterStateChange={state => {
        footer = state;
      }}
    />
  );
  for (const [index, url] of links.entries()) {
    if (index > 0) await userEvent.click(screen.getByText('Add another URL'));
    await userEvent.type(
      screen.getAllByPlaceholderText(/Paste GitHub/)[index],
      url
    );
  }
  const confirm = () => act(async () => panel.current?.triggerPrimary());
  await confirm();
  return {
    confirm,
    onClose,
    onSuccess,
    cancel: () => act(() => footer?.onBack()),
  };
}

describe('ToolImportPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockLoadType.mockResolvedValue({ data: [{ id: 'source-type' }] });
  });

  it('closes once every link is imported', async () => {
    mockExtractTool.mockResolvedValue({ sources: [file('Refunds')] });

    const { onSuccess } = await importLinks(good);

    expect(mockCreateSource).toHaveBeenCalledTimes(1);
    expect(mockCreateSource.mock.calls[0][4]).toBe('source-type');
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('saves nothing without the source type, and can be retried', async () => {
    mockExtractTool.mockResolvedValue({ sources: [file('Refunds')] });
    mockLoadType.mockResolvedValueOnce({ data: undefined });

    const { confirm, onSuccess } = await importLinks(good);
    expect(mockCreateSource).not.toHaveBeenCalled();
    expect(screen.getByText(/Nothing was imported/)).toBeInTheDocument();

    await confirm();
    expect(mockCreateSource).toHaveBeenCalledTimes(1);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('stays open and names the link that failed', async () => {
    mockExtractTool
      .mockResolvedValueOnce({ sources: [file('Refunds')] })
      .mockRejectedValueOnce(new Error('File not found.'));

    const { onSuccess, onClose, cancel } = await importLinks(good, bad);

    expect(mockCreateSource).toHaveBeenCalledTimes(1);
    expect(onSuccess).not.toHaveBeenCalled();
    expect(screen.getByText('Imported: Refunds')).toBeInTheDocument();
    expect(screen.getByText('File not found.')).toBeInTheDocument();
    expect(mockNotifications.show).toHaveBeenCalledWith(
      'Failed to import 1 item. Check the errors above.',
      expect.objectContaining({ severity: 'error' })
    );

    // Closing it now still refreshes the list with what was saved
    await cancel();
    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it('stays open when a link fails ahead of a long import', async () => {
    const many = ['a', 'b', 'c', 'd', 'e', 'f'].map(file);
    mockExtractTool
      .mockRejectedValueOnce(new Error('File not found.'))
      .mockResolvedValueOnce({ sources: many });

    const { confirm, onSuccess } = await importLinks(bad, good);
    expect(screen.getByText(/This will import 6 sources/)).toBeInTheDocument();
    await confirm();

    expect(mockCreateSource).toHaveBeenCalledTimes(6);
    expect(onSuccess).not.toHaveBeenCalled();
    expect(screen.getByText('File not found.')).toBeInTheDocument();
  });

  it('closes after the failed link is corrected and imported', async () => {
    mockExtractTool
      .mockResolvedValueOnce({ sources: [file('Refunds')] })
      .mockRejectedValueOnce(new Error('File not found.'))
      .mockResolvedValueOnce({ sources: [file('Returns')] });

    const { confirm, onSuccess } = await importLinks(good, bad);
    await userEvent.type(screen.getByDisplayValue(bad), 'x');
    await confirm();

    expect(mockCreateSource).toHaveBeenCalledTimes(2);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('does not save an imported link again after Back', async () => {
    const many = ['a', 'b', 'c', 'd', 'e', 'f'].map(file);
    mockExtractTool
      .mockResolvedValueOnce({ sources: [file('Refunds')] })
      .mockRejectedValueOnce(new Error('File not found.'))
      .mockResolvedValue({ sources: many });

    const { confirm, cancel } = await importLinks(good, bad);
    await userEvent.type(screen.getByDisplayValue(bad), 'x');
    await confirm();
    await cancel();
    await confirm();

    const fetchedLinks = mockExtractTool.mock.calls.map(call => call[1].url);
    expect(fetchedLinks).toEqual([good, bad, `${bad}x`, `${bad}x`]);
  });

  it('closes without a refresh when nothing was saved', async () => {
    mockExtractTool.mockRejectedValue(new Error('File not found.'));

    const { onSuccess, onClose, cancel } = await importLinks(bad);
    await cancel();

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it('says what is left out before it imports the rest', async () => {
    const url = 'https://www.notion.so/ab12';
    const reason = 'Databases are not imported.';
    mockExtractTool.mockResolvedValue({
      sources: [file('Refunds')],
      skipped: [{ title: 'Refund cases', reason, url }],
    });

    // Both links leave out the same database
    const { confirm, onSuccess } = await importLinks(good, `${good}?v=2`);

    expect(screen.getByText('1 item will be left out')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Refund cases' })).toHaveAttribute(
      'href',
      url
    );
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(mockCreateSource).not.toHaveBeenCalled();

    await confirm();

    expect(mockCreateSource).toHaveBeenCalledTimes(2);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('does not list a page that came in through another link', async () => {
    const url = 'https://www.notion.so/ab12';
    mockExtractTool
      .mockResolvedValueOnce({
        sources: [file('Refunds')],
        skipped: [{ title: 'Rules', reason: 'Try again.', url }],
      })
      .mockResolvedValueOnce({ sources: [{ ...file('Rules'), url }] });

    await importLinks(good, `${good}?v=2`);

    expect(mockCreateSource).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['oauth2', true],
    ['api_token', false],
  ])('offers Confluence subpages with %s: %s', (auth_kind, offered) => {
    const confluence = {
      ...github,
      tool_provider_type: { type_value: 'confluence' },
      auth_kind,
    } as unknown as Tool;
    render(
      <ToolImportPanel
        open
        tool={confluence}
        onClose={jest.fn()}
        onFooterStateChange={jest.fn()}
      />
    );
    expect(screen.queryAllByLabelText('Include subpages')).toHaveLength(
      offered ? 1 : 0
    );
  });
});

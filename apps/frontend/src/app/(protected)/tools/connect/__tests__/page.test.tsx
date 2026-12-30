import React, { StrictMode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { returnAfterConnect } from '@/utils/tool-connect-return';
import ToolConnectPage from '../page';

const mockFinish = jest.fn();
const mockReplace = jest.fn();
const mockShow = jest.fn();
const mockRouter = { replace: mockReplace };
const mockNotifications = { show: mockShow };
let mockParams = new URLSearchParams();

jest.mock('next/navigation', () => ({
  useRouter: () => mockRouter,
  useSearchParams: () => mockParams,
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => mockNotifications,
}));
jest.mock('@/components/layout/PageLayout', () => ({
  PageLayout: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
jest.mock('../../(list)/loading', () => ({
  __esModule: true,
  default: () => <div>Tools loading</div>,
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getToolsClient: () => ({ finishConnect: mockFinish }),
  })),
}));

beforeEach(() => {
  sessionStorage.clear();
  jest.clearAllMocks();
  mockFinish.mockResolvedValue({ name: 'Our Linear' });
});

it('finishes once and goes back to Tools', async () => {
  mockParams = new URLSearchParams('state=s&code=c&iss=https://mcp.linear.app');
  render(
    <StrictMode>
      <ToolConnectPage />
    </StrictMode>
  );
  expect(screen.getByText('Tools loading')).toBeInTheDocument();
  await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/tools'));
  expect(mockFinish).toHaveBeenCalledTimes(1);
  expect(mockFinish).toHaveBeenCalledWith({
    state: 's',
    code: 'c',
    iss: 'https://mcp.linear.app',
  });
  expect(mockShow).toHaveBeenCalledWith('Our Linear is connected', {
    severity: 'success',
  });
});

it('goes back to the task that asked for the approval', async () => {
  returnAfterConnect('https://linear.app/authorize?state=s', '/tasks/1?x=l');
  mockParams = new URLSearchParams('state=s&code=c');
  render(<ToolConnectPage />);
  await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/tasks/1?x=l'));
});

it('says so when the user did not approve', async () => {
  mockParams = new URLSearchParams('state=s&error=access_denied');
  render(<ToolConnectPage />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The connection was not approved.'
  );
  expect(mockFinish).not.toHaveBeenCalled();
});

it('shows why finishing failed', async () => {
  mockParams = new URLSearchParams('state=s&code=c');
  mockFinish.mockRejectedValue(new Error('This attempt has expired.'));
  render(<ToolConnectPage />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This attempt has expired.'
  );
  expect(mockReplace).not.toHaveBeenCalled();
});

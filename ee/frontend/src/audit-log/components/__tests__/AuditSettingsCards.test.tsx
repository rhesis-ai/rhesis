/**
 * Retention and privacy settings: loading and error states, read-only for a
 * role without `audit_log:manage` (the Auditor), the plan cap's 422, and the
 * EU AI Act and scheduler warnings.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
  AuditPrivacyCard,
  AuditRetentionCard,
  AuditSettingsNotices,
} from '../AuditSettingsCards';
import type { AuditLogSettings } from '../../types';

let canManage = true;

jest.mock('@/components/common/Can', () => ({
  useCan: (capability: string) =>
    capability === 'audit_log:manage' ? canManage : true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

const mockGetSettings = jest.fn();
const mockUpdateSettings = jest.fn();

jest.mock('../../api/audit-log-client', () => ({
  ...jest.requireActual('../../api/audit-log-client'),
  AuditLogClient: jest.fn().mockImplementation(() => ({
    getSettings: mockGetSettings,
    updateSettings: mockUpdateSettings,
  })),
}));

function settings(overrides: Partial<AuditLogSettings> = {}): AuditLogSettings {
  return {
    retention_days: 365,
    max_retention_days: 365,
    below_eu_ai_act_minimum: false,
    mask_ip: true,
    include_content: false,
    scheduled_jobs_running: true,
    ...overrides,
  };
}

function AuditLogSettingsSection() {
  return (
    <>
      <AuditSettingsNotices />
      <AuditRetentionCard />
      <AuditPrivacyCard />
    </>
  );
}

beforeEach(() => {
  jest.clearAllMocks();
  canManage = true;
  mockGetSettings.mockResolvedValue(settings());
});

describe('the retention and privacy cards', () => {
  it('shows a spinner while loading', () => {
    mockGetSettings.mockReturnValue(new Promise(() => {}));
    render(<AuditLogSettingsSection />);
    expect(screen.getAllByRole('progressbar')).toHaveLength(2);
  });

  it('shows the error when the settings cannot load', async () => {
    mockGetSettings.mockRejectedValue(new Error('API error: 500 - Boom'));
    render(<AuditLogSettingsSection />);
    expect(await screen.findAllByText('Boom')).toHaveLength(2);
  });

  it('shows the saved values, with secrets always redacted', async () => {
    render(<AuditLogSettingsSection />);
    expect(await screen.findByLabelText('1 year')).toBeChecked();
    expect(screen.getByLabelText('Mask IP addresses')).toBeChecked();
    expect(screen.getByLabelText('Include content')).not.toBeChecked();
    const redact = screen.getByLabelText('Redact secrets');
    expect(redact).toBeChecked();
    expect(redact).toBeDisabled();
    expect(screen.getByText('Up to 1 year on your plan')).toBeInTheDocument();
  });

  it('is read-only without audit_log:manage', async () => {
    canManage = false;
    render(<AuditLogSettingsSection />);
    expect(await screen.findByLabelText('1 year')).toBeDisabled();
    expect(screen.getByLabelText('Mask IP addresses')).toBeDisabled();
    expect(screen.getByLabelText('Include content')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Save retention' })
    ).not.toBeInTheDocument();
    expect(screen.getByText(/You can view these settings/)).toBeInTheDocument();
  });

  it('hides presets above the plan cap', async () => {
    render(<AuditLogSettingsSection />);
    expect(await screen.findByLabelText('1 year')).toBeEnabled();
    expect(screen.queryByLabelText('3 years')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Contact us' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^mailto:/)
    );
    expect(screen.queryByLabelText('Keep forever')).not.toBeInTheDocument();
  });

  it('saves six months, the EU AI Act minimum', async () => {
    mockUpdateSettings.mockResolvedValue(settings({ retention_days: 183 }));
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('6 months'));
    fireEvent.click(screen.getByRole('button', { name: 'Save retention' }));
    await waitFor(() =>
      expect(mockUpdateSettings).toHaveBeenCalledWith({ retention_days: 183 })
    );
  });

  it('saves a preset', async () => {
    mockGetSettings.mockResolvedValue(settings({ max_retention_days: 1095 }));
    mockUpdateSettings.mockResolvedValue(settings({ retention_days: 1095 }));
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('3 years'));
    fireEvent.click(screen.getByRole('button', { name: 'Save retention' }));
    await waitFor(() =>
      expect(mockUpdateSettings).toHaveBeenCalledWith({ retention_days: 1095 })
    );
  });

  it('holds back a custom value above the plan cap', async () => {
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('Custom'));
    fireEvent.change(screen.getByLabelText('Days'), {
      target: { value: '400' },
    });
    expect(screen.getByText('90 to 365 days')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Save retention' })
    ).toBeDisabled();
  });

  it('offers keep forever when nothing caps retention', async () => {
    mockGetSettings.mockResolvedValue(
      settings({ retention_days: 90, max_retention_days: null })
    );
    render(<AuditLogSettingsSection />);
    expect(await screen.findByLabelText('90 days')).toBeChecked();
    expect(screen.getByLabelText('Keep forever')).not.toBeChecked();
    expect(screen.getByLabelText('3 years')).toBeEnabled();
    fireEvent.click(screen.getByLabelText('Custom'));
    expect(screen.getByText('Up to 10 years')).toBeInTheDocument();
    expect(screen.getByText('90 to 3650 days')).toBeInTheDocument();
    expect(screen.queryByText(/your plan/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Need longer/)).not.toBeInTheDocument();
  });

  it('saves keep forever as no retention', async () => {
    mockGetSettings.mockResolvedValue(
      settings({ retention_days: 400, max_retention_days: null })
    );
    mockUpdateSettings.mockResolvedValue(
      settings({ retention_days: null, max_retention_days: null })
    );
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('Keep forever'));
    fireEvent.click(screen.getByRole('button', { name: 'Save retention' }));
    await waitFor(() =>
      expect(mockUpdateSettings).toHaveBeenCalledWith({ retention_days: null })
    );
  });

  it('shows the error when the save fails', async () => {
    mockUpdateSettings.mockRejectedValue(
      new Error(
        'API error: 422 - retention_days can be at most 365 on this plan'
      )
    );
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('Custom'));
    fireEvent.change(screen.getByLabelText('Days'), {
      target: { value: '200' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save retention' }));

    expect(
      await screen.findByText('retention_days can be at most 365 on this plan')
    ).toBeInTheDocument();
  });

  it('takes a custom value in range only', async () => {
    mockUpdateSettings.mockResolvedValue(settings({ retention_days: 200 }));
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('Custom'));
    const days = screen.getByLabelText('Days');
    const save = screen.getByRole('button', { name: 'Save retention' });

    fireEvent.change(days, { target: { value: '30' } });
    expect(save).toBeDisabled();

    fireEvent.change(days, { target: { value: '200' } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(mockUpdateSettings).toHaveBeenCalledWith({ retention_days: 200 })
    );
  });

  it('saves a privacy toggle at once', async () => {
    mockUpdateSettings.mockResolvedValue(settings({ mask_ip: false }));
    render(<AuditLogSettingsSection />);
    fireEvent.click(await screen.findByLabelText('Mask IP addresses'));
    await waitFor(() =>
      expect(mockUpdateSettings).toHaveBeenCalledWith({ mask_ip: false })
    );
    expect(
      screen.getByText(/events already recorded stay masked/)
    ).toBeInTheDocument();
  });

  it('warns, without blocking, below the EU AI Act minimum', async () => {
    mockGetSettings.mockResolvedValue(
      settings({ retention_days: 90, below_eu_ai_act_minimum: true })
    );
    render(<AuditLogSettingsSection />);
    expect(
      await screen.findByText(/90 days is shorter than the six months/)
    ).toBeInTheDocument();
  });

  it('warns when scheduled jobs are not running', async () => {
    mockGetSettings.mockResolvedValue(
      settings({ scheduled_jobs_running: false })
    );
    render(<AuditLogSettingsSection />);
    expect(
      await screen.findByText(/Scheduled jobs are not running/)
    ).toBeInTheDocument();
  });

  it('says nothing about scheduled jobs when the backend cannot tell', async () => {
    mockGetSettings.mockResolvedValue(
      settings({ scheduled_jobs_running: null })
    );
    render(<AuditLogSettingsSection />);
    await screen.findByLabelText('1 year');
    expect(
      screen.queryByText(/Scheduled jobs are not running/)
    ).not.toBeInTheDocument();
  });
});

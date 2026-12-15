'use client';

import * as React from 'react';
import { Alert } from '@mui/material';
import { PageLayout } from '@/components/layout/PageLayout';
import { useOrganization } from '@/contexts/OrganizationContext';
import { OrgSettingsProvider } from '@/contexts/OrgSettingsContext';
import OrganizationSettingsTabs from './OrganizationSettingsTabs';
import {
  ORG_SETTINGS_CRUMB,
  ORG_SETTINGS_DESCRIPTION,
  ORG_SETTINGS_TITLE,
} from './tabs';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { Capability } from '@/constants/capabilities';
import type { User } from '@/utils/api-client/interfaces/user';

interface OrganizationSettingsPageClientProps {
  /** Server-fetched first page of the team list — when present, the Team tab skips its initial client fetch. */
  initialTeamData?: User[];
  initialTeamTotalCount?: number;
}

export default function OrganizationSettingsPageClient({
  initialTeamData,
  initialTeamTotalCount = 0,
}: OrganizationSettingsPageClientProps) {
  const { organization, refresh } = useOrganization();

  const organizationName = organization?.name || 'Organization';

  const breadcrumbs = [
    { label: organizationName, href: '/organizations' },
    ORG_SETTINGS_CRUMB,
  ];

  const pageHeader = {
    title: ORG_SETTINGS_TITLE,
    description: ORG_SETTINGS_DESCRIPTION,
    breadcrumbs,
  };

  const gate = usePageAuthGate({
    capability: Capability.Organization.READ,
    resource: 'organization settings',
    ...pageHeader,
  });
  if (!gate.ready) return gate.node;

  if (!organization) {
    return (
      <PageLayout {...pageHeader}>
        <Alert severity="warning" sx={{ mb: 3 }}>
          No organization found. Please contact support.
        </Alert>
      </PageLayout>
    );
  }

  return (
    <PageLayout {...pageHeader}>
      <OrgSettingsProvider
        value={{
          organization,
          onUpdate: refresh,
          initialTeam: initialTeamData && {
            data: initialTeamData,
            totalCount: initialTeamTotalCount,
          },
        }}
      >
        <OrganizationSettingsTabs
          organization={organization}
          onUpdate={refresh}
        />
      </OrgSettingsProvider>
    </PageLayout>
  );
}

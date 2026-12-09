'use client';

import { PageLayout } from '@/components/layout/PageLayout';
import { useOrganization } from '@/contexts/OrganizationContext';
import { UsageProvider } from '@/contexts/UsageContext';
import UsageDetailTabs from './UsageDetailTabs';
import { USAGE_CRUMB, USAGE_DESCRIPTION, USAGE_TITLE } from './tabs';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { Capability } from '@/constants/capabilities';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import type { UsageResponse } from '@/utils/api-client/usage-client';

interface UsagePageClientProps {
  /** Server-fetched `GET /usage`; `undefined` falls back to the client fetch. */
  initialUsage?: UsageResponse;
}

export default function UsagePageClient({
  initialUsage,
}: UsagePageClientProps) {
  // Not Organization.READ: every Viewer holds that one for basic org
  // context, so it would not gate anything. Usage is billing data, so it
  // has its own admin-only capability, matching what the backend now
  // requires on GET /usage.
  const { organization } = useOrganization();
  useDocumentTitle('Usage · Organization');

  const organizationName = organization?.name || 'Organization';

  const breadcrumbs = [
    { label: organizationName, href: '/organizations' },
    USAGE_CRUMB,
  ];

  const pageHeader = {
    title: USAGE_TITLE,
    description: USAGE_DESCRIPTION,
    breadcrumbs,
  };

  const gate = usePageAuthGate({
    capability: Capability.Usage.READ,
    resource: 'usage',
    ...pageHeader,
  });
  if (!gate.ready) return gate.node;

  return (
    <PageLayout {...pageHeader}>
      {/*
        Mounted here rather than in the protected layout: this is the only
        page that reads usage, and `GET /usage` costs a license lookup plus
        a counting query per stock resource -- not worth paying on every
        protected navigation. Inside the `canRead` guard, so a user without
        the capability never fires a request that would only 403. Seeded
        with the server's response so the first paint already has data.
      */}
      <UsageProvider initialUsage={initialUsage}>
        <UsageDetailTabs />
      </UsageProvider>
    </PageLayout>
  );
}

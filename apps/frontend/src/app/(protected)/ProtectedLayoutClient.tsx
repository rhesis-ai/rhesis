'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import { usePathname } from 'next/navigation';
import { Box } from '@mui/material';
import AuthErrorBoundary from './error-boundary';
import VerificationBanner from '@/components/auth/VerificationBanner';
import QuotaBanner from '@/components/auth/QuotaBanner';
import SetPasswordBanner from '@/components/auth/SetPasswordBanner';
import { FeaturesProvider } from '@/contexts/FeaturesContext';
import type { FeaturesResponse } from '@/utils/api-client/features-client';
import { PermissionsProvider } from '@/contexts/PermissionsContext';
import { UsageProvider } from '@/contexts/UsageContext';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { AppShell } from '@/components/layout/AppShell';
import { Sidebar } from '@/components/navigation/Sidebar';
import { WebSocketProvider } from '@/contexts/WebSocketContext';
import { NotificationsProvider } from '@/contexts/NotificationsContext';
import NoProjectAccess from '@/components/common/NoProjectAccess';
import TermsAcceptanceGate from '@/components/auth/TermsAcceptanceGate';
import ModelSetupGate from '@/components/auth/ModelSetupGate';
import ProfileSurveyDialog from '@/components/onboarding/ProfileSurveyDialog';
import SessionExpiryWarning from '@/components/auth/SessionExpiryWarning';
import type { TermsStatus } from '@/utils/api-client/auth-client';

interface ExtendedUser {
  id: string;
  name?: string | null;
  email?: string | null;
  image?: string | null;
  organization_id?: string | null;
}

/**
 * Routes that render as standalone full-screen views without the app
 * navigation chrome (sidebar). The test-run comparison view opens in its own
 * tab and, per design, should not show the sidebar/navbar.
 */
const CHROMELESS_ROUTE_PATTERNS = [/^\/test-runs\/[^/]+\/compare\/?$/];

function isChromelessRoute(pathname: string | null): boolean {
  if (!pathname) return false;
  return CHROMELESS_ROUTE_PATTERNS.some(pattern => pattern.test(pathname));
}

/**
 * Pages that work without a project: creating one, the organization's own pages (leaving it
 * is one of them) and the person's own settings.
 */
const PROJECTLESS_ROUTE_PATTERN =
  /^\/(projects\/create-new|organizations|settings)(\/|$)/;

/**
 * Inner shell rendered only when the user has an organisation and the route
 * is not chromeless. Must be a child of ActiveProjectProvider so it can call
 * useActiveProject().
 */
function AppContent({
  children,
  isOnboarding,
}: {
  children: React.ReactNode;
  isOnboarding: boolean;
}) {
  const { projects, loading } = useActiveProject();
  const hasNoProjects = !loading && projects.length === 0;

  const needsProject = !PROJECTLESS_ROUTE_PATTERN.test(usePathname() ?? '');

  if (hasNoProjects && !isOnboarding && needsProject) {
    return (
      <AppShell sidebar={<Sidebar />}>
        <NoProjectAccess />
      </AppShell>
    );
  }

  return (
    <AppShell sidebar={<Sidebar />}>
      {children}
      <ProfileSurveyDialog />
    </AppShell>
  );
}

export function ProtectedLayoutClient({
  children,
  initialFeatures,
  initialPermissions,
  initialTermsStatus,
}: {
  children: React.ReactNode;
  /** Server-fetched `GET /features` result, seeds FeaturesProvider so nav-gating capabilities are known on first paint (no client-side loading window). Null on fetch failure — client falls back to its own fetch. */
  initialFeatures: FeaturesResponse | null;
  /** Server-fetched `GET /me/permissions` result for the active project, seeds PermissionsProvider for the same reason. Null when RBAC is off or the fetch failed. */
  initialPermissions: string[] | null;
  /** Server-fetched `GET /auth/terms-status` result, passed to `TermsAcceptanceGate` so it can decide without its own client-side fetch. Null on fetch failure — the gate falls back to fetching on mount. */
  initialTermsStatus: TermsStatus | null;
}) {
  const { data: session } = useSession();
  const pathname = usePathname();
  const user = session?.user as ExtendedUser | undefined;
  const isOnboarding =
    pathname === '/onboarding' ||
    (pathname?.startsWith('/onboarding/') ?? false);
  const chromeless = isChromelessRoute(pathname);
  const hasOrganization = !!user?.organization_id && !isOnboarding;

  const content =
    hasOrganization && !chromeless ? (
      <AppContent isOnboarding={isOnboarding}>{children}</AppContent>
    ) : (
      // During onboarding, when org is missing, or for chromeless routes
      // (e.g. the comparison tab) render without nav chrome
      <>{children}</>
    );

  return (
    <AuthErrorBoundary>
      <FeaturesProvider initialFeatures={initialFeatures}>
        <PermissionsProvider initialPermissions={initialPermissions}>
          <UsageProvider>
            <WebSocketProvider>
              <NotificationsProvider>
                <SessionExpiryWarning />
                {!isOnboarding && (
                  <TermsAcceptanceGate
                    initialTermsStatus={initialTermsStatus}
                  />
                )}
                {/* Hard gate: wraps the banners and chromeless routes too. */}
                <ModelSetupGate hasOrganization={hasOrganization}>
                  {!isOnboarding && !chromeless && (
                    <Box sx={{ '& > * + *': { display: 'none' } }}>
                      <QuotaBanner />
                      <VerificationBanner />
                      <SetPasswordBanner />
                    </Box>
                  )}
                  {content}
                </ModelSetupGate>
              </NotificationsProvider>
            </WebSocketProvider>
          </UsageProvider>
        </PermissionsProvider>
      </FeaturesProvider>
    </AuthErrorBoundary>
  );
}

export default ProtectedLayoutClient;

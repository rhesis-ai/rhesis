import * as React from 'react';
import { cache } from 'react';
import { Metadata } from 'next';
import { cookies } from 'next/headers';
import ThemeAwareLogo from '../components/common/ThemeAwareLogo';
import '../styles/fonts.css';
import '../styles/viewport-scaling.css';
import '../styles/nav-density.css';
import '../styles/forced-colors.css';
// Side-effect import: registers EE features into core's extension
// registries at module load. The actual @rhesis/ee-frontend import is
// contained in ee_bootstrap.ts (the only file allowed to do so). This
// pulls EE registrations into the server bundle; the same module is also
// pulled into the client bundle via consumers like the organization
// settings page, so registry state is populated wherever it is read.
import '../ee_bootstrap';
import '../lib/org-settings-tabs-bootstrap';
import {
  ScienceIcon,
  BiotechIcon,
  VpnKeyIcon,
  TestRunsIcon,
  ReportsIcon,
  AssessmentIcon,
  CategoryIcon,
  AutoGraphIcon,
  SmartToyIcon,
  EndpointsIcon,
  TasksIcon,
  JobsIcon,
  TerminalIcon,
  KnowledgeIcon,
  RequirementsIcon,
  KidStarIcon,
  ForumIcon,
  RateReviewIcon,
  TracesIcon,
  PlaygroundIcon,
  AccountTreeIcon,
  EngineeringIcon,
  BuildIcon,
} from '@/components/icons';
import { auth } from '../auth';
import { handleSignIn, handleSignOut } from '../actions/auth';
import { LayoutContent } from '../components/layout/LayoutContent';
import {
  createServerApiFactory,
  getServerIdentity,
} from '../utils/api-client/server-factory';
import { cachedOrganization } from '../utils/organization-cache';
import { cachedAcrossRequests, userKey } from '../utils/server-request-cache';
import { getServerActiveProjectId } from '../utils/server-active-project';
import { fetchQuickStartEnabledServer } from '../utils/quick_start.server';
import {
  type NavigationItem,
  type BrandingProps,
  type AuthenticationProps,
} from '../types/navigation';
import { type Project } from '../utils/api-client/interfaces/project';
import { type Organization } from '../utils/api-client/interfaces/organization';
import { type UserSettings } from '../utils/api-client/interfaces/user';
import { type Session } from 'next-auth';
import ThemeContextProvider from '../components/providers/ThemeProvider';
import {
  getServerBranding,
  resolveAccessibilityMode,
  resolveBranding,
  brandFontFileName,
  brandFontUrl,
  brandFontWeights,
  type BrandFont,
} from '../config/branding';
import { readPublicEnv } from '../config/runtime-config';
import { BACKGROUND_DEFAULT } from '../styles/theme-background';
import { VH_ZOOM_PROBE_SCRIPT } from '../styles/viewport-scaling';
import { Capability } from '../constants/capabilities';

// Mark this layout as dynamic since it uses server-side authentication
export const dynamic = 'force-dynamic';

/**
 * Sets `data-theme-mode` before first paint. Until the visitor picks a mode
 * themselves, the browser's `prefers-color-scheme` decides on every load, even
 * over the cookie the server rendered from. Kept inline and render-blocking on
 * purpose — deferring it would paint the wrong mode first and flash.
 */
const THEME_MODE_SCRIPT = `(function(){try{
  var el=document.documentElement;
  var stored=localStorage.getItem('theme-mode');
  var explicit=localStorage.getItem('theme-mode-explicit');
  var mode=explicit&&(stored==='dark'||stored==='light')?stored:
    (window.matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');
  el.setAttribute('data-theme-mode',mode);
}catch(e){}})();`;

/**
 * Paints the page background from `data-theme-mode` before React hydrates.
 *
 * The script above fixes which mode the provider picks, but not the first
 * paint: MUI's styles are server-rendered through `AppRouterCacheProvider`
 * from `initialMode`, so without a cookie the served HTML is always light. A
 * dark-OS visitor would see a white page until hydration swapped it — measured
 * at over a second on a throttled CPU. These two rules are the only styling
 * that has to be right before hydration; everything else is below the fold of
 * perception.
 *
 * The values come from `theme-background.ts`, not `theme.ts` — that file is
 * `'use client'`, and importing a value from it here (a Server Component)
 * yields a client reference, which rendered `background-color:undefined`.
 */
const THEME_MODE_STYLE = (['dark', 'light'] as const)
  .map(
    mode => `html[data-theme-mode='${mode}']{color-scheme:${mode}}
html[data-theme-mode='${mode}'],html[data-theme-mode='${mode}'] body{background-color:${BACKGROUND_DEFAULT[mode]}}`
  )
  .join('\n');

/** Extension → the `format()` hint browsers use to skip formats they can't read. */
const FONT_FORMATS: Record<string, string> = {
  '.ttf': 'truetype',
  '.otf': 'opentype',
  '.woff': 'woff',
  '.woff2': 'woff2',
};

function buildFontFaceCss(font: BrandFont): string {
  return brandFontWeights(font)
    .map(w => {
      const file = brandFontFileName(font, w);
      const format =
        FONT_FORMATS[file.slice(file.lastIndexOf('.'))] ?? 'truetype';
      return `@font-face{font-family:"${font.family}";font-weight:${w};font-style:normal;font-display:swap;src:url("${brandFontUrl(font, w)}") format("${format}")}`;
    })
    .join('\n');
}

/**
 * The session, resolved once per request.
 *
 * Wrapped for the same reason as `getRequestOrganization` below, and because
 * that function has to take no arguments: `cache()` keys on argument identity,
 * and `auth()` hands back a fresh object each call, so passing the session in
 * would miss the cache every time and re-fetch the organisation.
 */
const getRequestSession = cache(
  async (): Promise<Session | null> => auth().catch(() => null)
);

/**
 * The caller's organisation, fetched once per request.
 *
 * `cache()` is what makes this safe to call from both `generateMetadata` and
 * the layout body: Next renders them in the same request, so the second call
 * returns the first one's result instead of issuing a second backend round
 * trip. Without it, adding org branding to the metadata would have doubled the
 * organisation lookups on every page.
 *
 * Returns null rather than throwing on failure — branding then falls back to
 * the deployment env vars, which is the right outcome for a transient backend
 * error. Losing the organisation's colours is survivable; a 500 on the root
 * layout is not.
 */
const getRequestOrganization = cache(async (): Promise<Organization | null> => {
  const session = await getRequestSession();
  const organizationId = session?.user?.organization_id;
  const userId = session?.user?.id;
  if (!organizationId || !userId || session.error) return null;
  try {
    // Across requests too: every sidebar prefetch re-runs generateMetadata.
    return await cachedOrganization(userId, organizationId, async () => {
      const clientFactory = await createServerApiFactory();
      return clientFactory
        .getOrganizationsClient()
        .getOrganization(organizationId);
    });
  } catch {
    return null;
  }
});

// This function will be used to get navigation items with dynamic data
async function getNavigationItems(
  organization: Organization | null,
  // Only a fallback: the real organisation name replaces it whenever the
  // lookup succeeded. It matters on the paths where it can't — no session yet,
  // or the request failed — since that is where a branded deployment would
  // otherwise flash "Rhesis AI" in its sidebar.
  fallbackName: string
): Promise<{
  items: NavigationItem[];
  organizationName: string;
}> {
  'use server';

  const organizationName = organization?.name || fallbackName;

  const navItems = [
    {
      kind: 'page',
      segment: 'architect',
      title: 'Architect',
      icon: <EngineeringIcon key="architect-icon" />,
      requiredPermission: Capability.Architect.READ,
    },
    // DEFINE section — core definition items
    {
      kind: 'header',
      title: 'Define',
    },
    {
      kind: 'page',
      segment: 'knowledge',
      title: 'Knowledge',
      icon: <KnowledgeIcon key="knowledge-icon" />,
      requiredPermission: Capability.Source.READ,
    },
    {
      kind: 'page',
      segment: 'requirements',
      title: 'Requirements',
      icon: <RequirementsIcon key="requirements-icon" />,
      requiredPermission: Capability.Requirement.READ,
    },
    {
      kind: 'page',
      segment: 'metrics',
      title: 'Metrics',
      icon: <AutoGraphIcon key="metrics-icon" />,
      requiredPermission: Capability.Metric.READ,
    },
    // GENERATE section — creation and exploration tools
    {
      kind: 'header',
      title: 'Generate',
    },
    {
      kind: 'page',
      segment: 'playground',
      title: 'Playground',
      icon: <PlaygroundIcon key="playground-icon" />,
      requiredPermission: Capability.Playground.USE,
    },
    {
      kind: 'page',
      segment: 'explorer',
      title: 'Explorer',
      icon: <AccountTreeIcon key="explorer-icon" />,
      requiredPermission: Capability.Explorer.READ,
    },
    {
      kind: 'page',
      segment: 'tests',
      title: 'Tests',
      icon: <ScienceIcon key="tests-icon" />,
      requiredPermission: Capability.Test.READ,
    },
    {
      kind: 'page',
      segment: 'test-sets',
      title: 'Test Sets',
      icon: <CategoryIcon key="test-sets-icon" />,
      requiredPermission: Capability.TestSet.READ,
    },
    // IMPROVE section — analysis and iteration
    {
      kind: 'header',
      title: 'Improve',
    },
    {
      kind: 'page',
      segment: 'insights',
      title: 'Insights',
      icon: <AssessmentIcon key="insights-icon" />,
      requiredPermission: Capability.TestResult.READ,
    },
    {
      kind: 'page',
      segment: 'test-runs',
      title: 'Test Runs',
      icon: <TestRunsIcon key="test-runs-icon" />,
      requiredPermission: Capability.TestRun.READ,
    },
    {
      kind: 'page',
      segment: 'experiments',
      title: 'Experiments',
      icon: <BiotechIcon key="experiments-icon" />,
      requiredPermission: Capability.Experiment.READ,
    },
    {
      kind: 'page',
      segment: 'traces',
      title: 'Traces',
      icon: <TracesIcon key="traces-icon" />,
      requiredPermission: Capability.Telemetry.READ,
    },
    {
      kind: 'page',
      segment: 'annotations',
      title: 'Annotations',
      icon: <RateReviewIcon key="annotations-icon" />,
      requiredPermission: Capability.Annotation.READ,
    },
    // TRACK section — release reports, follow-ups and background work.
    {
      kind: 'header',
      title: 'Track',
    },
    {
      kind: 'page',
      segment: 'sessions',
      title: 'Sessions',
      icon: <TerminalIcon key="sessions-icon" />,
      requiredPermission: Capability.DevSession.READ,
    },
    {
      kind: 'page',
      segment: 'jobs',
      title: 'Jobs',
      icon: <JobsIcon key="jobs-icon" />,
      requiredPermission: Capability.Job.READ,
    },
    {
      kind: 'page',
      segment: 'reports',
      title: 'Reports',
      icon: <ReportsIcon key="reports-icon" />,
      requiredPermission: Capability.Report.READ,
    },
    {
      kind: 'page',
      segment: 'tasks',
      title: 'Tasks',
      icon: <TasksIcon key="tasks-icon" />,
      requiredPermission: Capability.Task.READ,
    },
    // CONNECT section — tools and infrastructure.
    {
      kind: 'header',
      title: 'CONNECT',
    },
    {
      kind: 'page',
      segment: 'endpoints',
      title: 'Endpoints',
      icon: <EndpointsIcon key="endpoints-icon" />,
      requiredPermission: Capability.Endpoint.READ,
    },
    {
      kind: 'page',
      segment: 'models',
      title: 'Models',
      icon: <SmartToyIcon key="models-icon" />,
      requiredPermission: Capability.Model.READ,
    },
    {
      kind: 'page',
      segment: 'tools',
      title: 'Tools',
      icon: <BuildIcon key="tool-icon" />,
      requiredPermission: Capability.Tool.READ,
    },
    {
      kind: 'page',
      segment: 'tokens',
      title: 'API',
      icon: <VpnKeyIcon key="tokens-icon" />,
      requiredPermission: Capability.Token.READ,
    },
    // Divider before footer links
    {
      kind: 'divider',
    },
    // Footer external links (rendered as a white card in the sidebar)
    {
      kind: 'link',
      title: 'Star Rhesis',
      href: 'https://github.com/rhesis-ai/rhesis',
      icon: <KidStarIcon key="star-icon" />,
      external: true,
    },
    {
      kind: 'action',
      title: 'Support',
      action: 'support',
      icon: <ForumIcon key="support-icon" />,
    },
  ];

  return {
    items: navItems as NavigationItem[],
    organizationName,
  };
}

const USER_DATA_TTL_MS = 30_000;

/**
 * The active project, and the full member-project list for the switcher,
 * fetched server-side so the sidebar/switcher render on first paint without a
 * flash. Without `projects`, `ActiveProjectProvider` always issued a client-side
 * `GET /projects/mine` on mount; this seeds that list so the client effect can
 * skip the round trip (falling back to fetching itself if this failed).
 *
 * `settings` seeds `useUserSettings`'s cache too (see `ActiveProjectProvider`),
 * so the `default_project` fallback lookup it otherwise does with a client
 * `GET /users/settings` (needed whenever there's no active-project cookie yet,
 * e.g. a brand-new session) is already answered.
 *
 * Both are kept across requests per user (see `server-request-cache.ts`).
 */
async function loadUserData(session: Session | null): Promise<{
  projects: Project[] | null;
  settings: UserSettings | null;
}> {
  if (!session || session.error || !session.user?.organization_id) {
    return { projects: null, settings: null };
  }
  const [factory, identity] = await Promise.all([
    createServerApiFactory(),
    getServerIdentity(),
  ]);
  const cached = <T,>(name: string, load: () => Promise<T>) =>
    identity
      ? cachedAcrossRequests(
          `${name}:${userKey(identity)}`,
          USER_DATA_TTL_MS,
          load
        )
      : load();
  const [projectsResult, settingsResult] = await Promise.allSettled([
    cached('projects-mine', () => factory.getProjectsClient().getMyProjects()),
    cached('user-settings', () => factory.getUsersClient().getUserSettings()),
  ]);
  return {
    projects:
      projectsResult.status === 'fulfilled' ? projectsResult.value : null,
    settings:
      settingsResult.status === 'fulfilled' ? settingsResult.value : null,
  };
}

/**
 * A function rather than a static `metadata` object so the favicon and product
 * name are resolved per request — from the caller's organisation first, then
 * the environment — letting one image serve deployments, and one deployment
 * serve organisations, with different branding.
 */
export async function generateMetadata(): Promise<Metadata> {
  const organization = await getRequestOrganization();
  const { faviconUrl, productName, isDefaultProductName } = resolveBranding(
    getServerBranding(),
    organization?.organization_settings?.branding
  );

  return {
    title: {
      // Pages set a bare `title` ('Architect'); this supplies the suffix.
      template: `%s | ${productName}`,
      default: productName,
    },
    // The Rhesis tagline would be wrong copy on a rebranded deployment, so a
    // configured product name replaces it rather than being appended to it.
    description: isDefaultProductName
      ? 'Rhesis AI | OSS Gen AI Testing Platform'
      : productName,
    icons: {
      icon: faviconUrl,
    },
  };
}

const AUTHENTICATION: AuthenticationProps = {
  signIn: handleSignIn,
  signOut: handleSignOut,
};

export default async function RootLayout(props: { children: React.ReactNode }) {
  // None of these depend on each other, so they run together rather than in
  // series. The project list and user settings need the session, and start as
  // soon as it resolves.
  const [
    session,
    cookieStore,
    organization,
    projectId,
    initialQuickStart,
    userData,
  ] = await Promise.all([
    getRequestSession(),
    cookies(),
    // Already awaited by `generateMetadata` on this request, so a cache hit.
    getRequestOrganization(),
    getServerActiveProjectId(),
    // Fetched once here (unauthenticated `GET /auth/providers`) and threaded
    // down via `QuickStartProvider` — see `fetchQuickStartEnabledServer`'s
    // docstring for why this replaced two separate client-side
    // `/api/auth-config` calls.
    fetchQuickStartEnabledServer(),
    getRequestSession().then(loadUserData),
  ]);

  // Only an explicit choice pins the mode. When the cookie is absent we leave
  // `data-theme-mode` off the <html> element so the pre-paint script below can
  // resolve it from the browser's `prefers-color-scheme` — stamping 'light'
  // here made `ThemeContextProvider`'s layout effect match the attribute and
  // return early, so a first-time visitor never got their system dark mode.
  const themeCookie = cookieStore.get('theme-mode')?.value;
  const storedThemeMode =
    themeCookie === 'dark' || themeCookie === 'light' ? themeCookie : undefined;

  // Branding is read here rather than in a client component because its env
  // vars carry no `NEXT_PUBLIC_` prefix — see `config/branding.ts`. Reading it
  // on the server and passing it down as props also keeps the server-rendered
  // markup and the hydrated tree in agreement.
  const deploymentBranding = getServerBranding();
  const branding = resolveBranding(
    deploymentBranding,
    organization?.organization_settings?.branding
  );

  // Get navigation with dynamic organization name
  const { items: navigation, organizationName } = await getNavigationItems(
    organization,
    branding.productName
  );

  const brandingProps: BrandingProps = {
    title: organizationName,
    logo: <ThemeAwareLogo productName={branding.productName} />,
    iconUrl: branding.faviconUrl,
    productName: branding.productName,
    fontFamily: branding.font?.family,
    homeUrl: '/architect',
  };
  // The browser's copy of the deployment config; see `config/runtime-config.ts`.
  //
  // The branding here is the *deployment's*, before any organisation override
  // — the opposite of everything else on this page, which uses the resolved
  // value. The settings form needs it to show what an empty field inherits,
  // and it cannot read `BRAND_*` itself: those carry no `NEXT_PUBLIC_` prefix,
  // so in a client bundle every read compiles to `undefined`. Env vars do not
  // change at runtime, so this never goes stale.
  const runtimeEnvScript = `window.__ENV__=${JSON.stringify({
    ...readPublicEnv(),
    deploymentBranding: {
      primaryColor: deploymentBranding.primaryColor,
      secondaryColor: deploymentBranding.secondaryColor,
      faviconUrl: deploymentBranding.faviconUrl,
      productName: deploymentBranding.productName,
      fontFamily: deploymentBranding.font?.family,
      accessibilityMode: deploymentBranding.accessibilityMode,
    },
  }).replace(/</g, '\\u003c')};`;

  const initialProjects = userData.projects;
  const initialUserSettings = userData.settings;
  const initialActiveProject =
    projectId && initialProjects
      ? (initialProjects.find(p => String(p.id) === projectId) ?? null)
      : null;

  const accessibilityMode = resolveAccessibilityMode({
    deployment: deploymentBranding.accessibilityMode,
    organization: organization?.organization_settings?.accessibility?.mode,
    user: initialUserSettings?.ui?.accessibility_mode,
  });

  return (
    <html lang="en" suppressHydrationWarning data-theme-mode={storedThemeMode}>
      <head>
        {/*
          Plain inline script rather than `next/script` with
          `beforeInteractive`: that renders a `self.__next_s` push drained by
          the client bootstrap, which both logs a React 19 console error and
          gives up the guarantee that `__ENV__` exists before any client code
          reads it. Inline in <head> it is in the initial HTML.
        */}
        <script
          id="rhesis-runtime-env"
          dangerouslySetInnerHTML={{ __html: runtimeEnvScript }}
        />
        {/*
          Runs before first paint: when the visitor has made no explicit choice,
          resolve the mode from the browser instead of defaulting to light.
          `ThemeContextProvider` reads the attribute this sets, so the two agree
          and there is no flash.
        */}
        <script
          id="rhesis-theme-mode"
          dangerouslySetInnerHTML={{ __html: THEME_MODE_SCRIPT }}
        />
        <style
          id="rhesis-theme-mode-paint"
          dangerouslySetInnerHTML={{ __html: THEME_MODE_STYLE }}
        />
        {/* Before first paint, so the shell's viewport heights are right from
            the start — see `VH_ZOOM_PROBE_SCRIPT`. */}
        <script
          id="rhesis-vh-zoom-probe"
          dangerouslySetInnerHTML={{ __html: VH_ZOOM_PROBE_SCRIPT }}
        />
        {branding.font?.source === 'google' && (
          <link
            rel="stylesheet"
            href={branding.font.googleHref}
            crossOrigin="anonymous"
          />
        )}
        {branding.font && branding.font.source !== 'google' && (
          <style
            id="rhesis-brand-font"
            dangerouslySetInnerHTML={{
              __html: buildFontFaceCss(branding.font),
            }}
          />
        )}
      </head>
      <body suppressHydrationWarning>
        <ThemeContextProvider
          disableTransitionOnChange
          initialMode={storedThemeMode ?? 'light'}
          brandColors={{
            primary: branding.primaryColor,
            secondary: branding.secondaryColor,
            fontFamily: branding.font?.family,
            accessibilityMode,
          }}
        >
          <LayoutContent
            session={session}
            navigation={navigation}
            branding={brandingProps}
            authentication={AUTHENTICATION}
            initialActiveProject={initialActiveProject}
            initialProjects={initialProjects}
            initialUserSettings={initialUserSettings}
            initialOrganization={organization}
            initialQuickStart={initialQuickStart}
          >
            {props.children}
          </LayoutContent>
        </ThemeContextProvider>
      </body>
    </html>
  );
}

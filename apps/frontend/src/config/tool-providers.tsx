import React from 'react';
import {
  SiNotion,
  SiGithub,
  SiJira,
  SiConfluence,
  SiGitlab,
  SiShortcut,
  SiLinear,
  SiAsana,
  SiTrello,
  SiClickup,
} from '@icons-pack/react-simple-icons';

/**
 * Tool Provider Configuration
 *
 * This file contains all configuration related to tool providers including:
 * - Supported providers (aligned with backend ToolProviderType values)
 * - Provider icons and branding
 */

// Providers that support the extract action (REST or MCP — backend picks transport).
// Must stay in sync with the backend provider manifests' extract actions.
export const EXTRACT_PROVIDERS = [
  'notion',
  'github',
  'gitlab',
  'shortcut',
  'asana',
  'azure_devops',
  'linear',
  'trello',
  'clickup',
  'confluence',
  'monday',
];

const TOOL_PROVIDER_DISPLAY_NAMES: Record<string, string> = {
  azure_devops: 'Azure DevOps',
  clickup: 'ClickUp',
  monday: 'monday.com',
};

export function formatToolProviderDisplayName(typeValue: string): string {
  return (
    TOOL_PROVIDER_DISPLAY_NAMES[typeValue] ??
    typeValue.charAt(0).toUpperCase() + typeValue.slice(1)
  );
}

/** @deprecated Use EXTRACT_PROVIDERS */
export const REST_PROVIDERS = EXTRACT_PROVIDERS;

// Short description of what each provider is used for in Rhesis
export const TOOL_PROVIDER_DESCRIPTIONS: Record<string, string> = {
  notion: 'Pull pages and databases into your knowledge base as test context',
  github: 'Pull files and docs from your repositories into your knowledge base',
  jira: 'Create Jira issues directly from Rhesis tasks',
  confluence: 'Import Confluence pages into your knowledge base',
  gitlab: 'Import issues, merge requests, and wiki pages from GitLab projects',
  shortcut: 'Import stories and epics from Shortcut into your knowledge base',
  asana: 'Import tasks and projects from Asana into your knowledge base',
  clickup: 'Import tasks and documents from ClickUp into your knowledge base',
  linear:
    'Import issues and project context from Linear into your knowledge base',
  azure_devops:
    'Import work items, epics, and user stories from Azure DevOps boards',
  trello:
    'Import boards, lists, and cards from Trello into your knowledge base',
  monday:
    'Import boards, items, and docs from monday.com into your knowledge base',
};

/**
 * Azure DevOps has no icon in `react-simple-icons`, so it is drawn here.
 *
 * The explicit size matters: an `<svg>` with only a `viewBox` has no intrinsic
 * dimensions and expands to fill whatever contains it. The other icons carry
 * their own default, so leaving this one unsized made it the odd one out and
 * blew out the tile it sat in.
 */
/** Matches `theme.iconSizes.medium`, which is what the tiles and cards use. */
const PROVIDER_ICON_SIZE = 24;

function AzureDevOpsIcon({ size = 24 }: { size?: number }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      role="img"
      aria-label="Azure DevOps"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path
        fill="currentColor"
        d="M21 4.6v12.3l-5 4.1-7.8-2.8v2.8L3.9 17.4l11.4.9V5.1L21 4.6zM15.5 6 8.2 8.9v6.2L3 13.2V8.5l5.2-2.1L15.5 3v3z"
      />
    </svg>
  );
}

const MONDAY_RED = '#F62B54'; // Intentional: monday.com brand colour
const MONDAY_YELLOW = '#FFCC00'; // Intentional: monday.com brand colour
const MONDAY_GREEN = '#00CA72'; // Intentional: monday.com brand colour

/** monday.com has no icon in `react-simple-icons` either; these are its official paths. */
function MondayIcon({ size = 24 }: { size?: number }) {
  return (
    <svg
      viewBox="0 -50 256 256"
      width={size}
      height={size}
      role="img"
      aria-label="monday.com"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path
        fill={MONDAY_RED}
        d="M31.8,153.5 C20.3,153.5 9.7,147.3 4,137.3 C-1.6,127.4 -1.3,115.1 4.9,105.5 L62.2,15.4 C68.2,5.5 79,-0.3 90.6,0 C102.1,0.3 112.5,6.7 118,16.9 C123.3,27 122.6,39.2 116.2,48.7 L58.9,138.8 C53,148 42.8,153.5 31.8,153.5 L31.8,153.5 Z"
      />
      <path
        fill={MONDAY_YELLOW}
        d="M130.3,153.5 C118.7,153.5 108,147.3 102.4,137.4 C96.8,127.4 97.2,115.2 103.3,105.6 L160.6,15.7 C166.5,5.7 177.3,-0.3 188.9,0 C200.6,0.3 211.2,6.8 216.5,17 C221.8,27.2 221.1,39.5 214.5,48.9 L157.2,138.8 C151.3,148 141.2,153.5 130.3,153.5 Z"
      />
      <ellipse cx="226.5" cy="125.3" rx="29.5" ry="28.9" fill={MONDAY_GREEN} />
    </svg>
  );
}

// Provider icon mapping
/**
 * Provider icon mapping.
 *
 * Every entry renders at the same size. These previously carried `h-8 w-8`,
 * Tailwind classes that did nothing because this project styles with MUI, so
 * each icon silently fell back to whatever it shipped with.
 */
export const TOOL_PROVIDER_ICONS: Record<string, React.ReactNode> = {
  notion: <SiNotion size={PROVIDER_ICON_SIZE} />,
  github: <SiGithub size={PROVIDER_ICON_SIZE} />,
  jira: <SiJira size={PROVIDER_ICON_SIZE} />,
  confluence: <SiConfluence size={PROVIDER_ICON_SIZE} />,
  gitlab: <SiGitlab size={PROVIDER_ICON_SIZE} />,
  shortcut: <SiShortcut size={PROVIDER_ICON_SIZE} />,
  asana: <SiAsana size={PROVIDER_ICON_SIZE} />,
  linear: <SiLinear size={PROVIDER_ICON_SIZE} />,
  azure_devops: <AzureDevOpsIcon size={PROVIDER_ICON_SIZE} />,
  trello: <SiTrello size={PROVIDER_ICON_SIZE} />,
  clickup: <SiClickup size={PROVIDER_ICON_SIZE} />,
  monday: <MondayIcon size={PROVIDER_ICON_SIZE} />,
};

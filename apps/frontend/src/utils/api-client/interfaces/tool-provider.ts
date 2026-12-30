/**
 * Provider metadata served by `GET /tools/providers`.
 *
 * Mirrors `ProviderManifest.serialize()` in
 * `apps/backend/.../services/tool/providers/spec.py`. These facts used to be
 * duplicated as frontend constants and per-provider branches in the connection
 * drawer, which drifted from the backend whenever a provider changed.
 */

/** Where a field is persisted on the tool. */
export type ToolFieldStore = 'credentials' | 'metadata';

/** How a connection obtains its credential. Mirrors the backend `AuthKind`. */
export const ToolAuthKind = {
  API_TOKEN: 'api_token',
  OAUTH2: 'oauth2',
  /** Not offered by any provider yet. */
  REDIRECT_TOKEN: 'redirect_token',
} as const;

export type ToolAuthKind = (typeof ToolAuthKind)[keyof typeof ToolAuthKind];

/** What a provider can do. Mirrors the backend `ToolAction`. */
export const ToolAction = {
  CREATE_TICKET: 'create_ticket',
} as const;

export interface ToolAuthMethod {
  kind: ToolAuthKind;
  label: string;
  help_url: string;
  /**
   * Whether this deployment can actually offer the method. Always true for
   * `api_token`; an OAuth method is only available where the install has
   * client credentials configured, which is why this is resolved server-side
   * rather than assumed.
   */
  available: boolean;
  /** False when connections made this way cannot create issues, though others can. */
  creates_issues?: boolean;
}

export interface ToolProviderField {
  /** Dotted for nested metadata, e.g. `project.namespace`. */
  key: string;
  label: string;
  store: ToolFieldStore;
  required: boolean;
  secret: boolean;
  preserve_on_update: boolean;
  placeholder: string;
  help_text: string;
  help_url: string;
}

export interface ToolProvider {
  /** Matches the `ToolProviderType` lookup's `type_value`. */
  key: string;
  display_name: string;
  description: string;
  auth_methods: ToolAuthMethod[];
  fields: ToolProviderField[];
  /** Sorted action names, e.g. `['extract', 'test_connection']`. */
  actions: string[];
}

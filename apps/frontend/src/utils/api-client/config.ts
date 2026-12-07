import { CLIENT_HEADER, WEB_CLIENT } from '../provenance';
import { getBaseUrl } from '../url-resolver';

export const API_CONFIG = {
  baseUrl: getBaseUrl(),
  defaultHeaders: {
    'Content-Type': 'application/json',
    [CLIENT_HEADER]: WEB_CLIENT,
  },
} as const;

// Type for endpoints to ensure type safety
export const API_ENDPOINTS = {
  explorer: '/explorer',
  tests: '/tests',
  testSets: '/test_sets',
  tokens: '/tokens',
  services: '/services',
  endpoints: '/endpoints',
  organizations: '/organizations',
  users: '/users',
  projects: '/projects',
  testRuns: '/test_runs',
  testResults: '/test_results',
  testConfigurations: '/test_configurations',
  testRunSchedules: '/test_run_schedules',
  devSessions: '/dev_sessions',
  prompts: '/prompts',
  statuses: '/statuses',
  tags: '/tags',
  requirements: '/requirements',
  topics: '/topics',
  categories: '/categories',
  type_lookups: '/type_lookups',
  metrics: '/metrics',
  savedTargets: '/saved_targets',
  models: '/models',
  comments: '/comments',
  tasks: '/tasks',
  jobs: '/jobs',
  annotations: '/annotations',
  sources: '/sources',
  tools: '/tools',
  telemetry: '/telemetry',
  files: '/files',
  insights: '/insights',
  reports: '/reports',
} as const;

export const ENTITY_TYPES = {
  test: 'Test',
  testSet: 'TestSet',
  token: 'Token',
  service: 'Service',
  endpoint: 'Endpoint',
  organization: 'Organization',
  user: 'User',
  project: 'Project',
  testRun: 'TestRun',
  testResult: 'TestResult',
  testConfiguration: 'TestConfiguration',
  prompt: 'Prompt',
  status: 'Status',
  tag: 'Tag',
  requirement: 'Requirement',
  topic: 'Topic',
  category: 'Category',
  source: 'Source',
} as const;

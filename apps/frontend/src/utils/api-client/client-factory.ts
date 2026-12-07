import { ExplorerClient } from './explorer-client';
import { ArchitectClient } from './architect-client';
import { TestSetsClient } from './test-sets-client';
import { TokensClient } from './tokens-client';
import { ServicesClient } from './services-client';
import { EndpointsClient } from './endpoints-client';
import { OrganizationsClient } from './organizations-client';
import { TestsClient } from './tests-client';
import { UsersClient } from './users-client';
import { ProjectsClient } from './projects-client';
import { TestRunsClient } from './test-runs-client';
import { TestConfigurationsClient } from './test-configurations-client';
import { TestRunSchedulesClient } from './test-run-schedules-client';
import { PromptsClient } from './prompts-client';
import { StatusClient } from './status-client';
import { RequirementClient } from './requirement-client';
import { ReportsClient } from './reports-client';
import { TopicClient } from './topic-client';
import { CategoryClient } from './category-client';
import { TypeLookupClient } from './type-lookup-client';
import { TestResultsClient } from './test-results-client';
import { MetricsClient } from './metrics-client';
import { MetricTuningClient } from './metric-tuning-client';
import { SavedTargetsClient } from '@/utils/api-client/saved-targets-client';
import { ModelsClient } from './models-client';
import { TagsClient } from './tags-client';
import { CommentsClient } from './comments-client';
import { JobsClient } from './jobs-client';
import { TasksClient } from './tasks-client';
import { AnnotationsClient } from './annotations-client';
import { SourcesClient } from './sources-client';
import { RecycleClient } from './recycle-client';
import { ToolsClient } from './tools-client';
import { TelemetryClient } from './telemetry-client';
import { GarakClient } from './garak-client';
import { OwaspClient } from './owasp-client';
import { ImportClient } from './import-client';
import { FilesClient } from './files-client';
import { FeaturesClient } from './features-client';
import { UsageClient } from './usage-client';
import { PermissionsClient } from './permissions-client';
import { ParametersClient } from './parameters-client';
import { PreflightClient } from './preflight-client';
import { ResolveClient } from './resolve-client';
import { InsightsClient } from './insights-client';
import { NotificationsClient } from './notifications-client';
import { OAuthClient } from './oauth-client';
import { DevSessionsClient } from './dev-sessions-client';

export class ApiClientFactory {
  private sessionToken?: string;
  private projectId?: string;
  private explorerClient: ExplorerClient | null = null;
  private metricsClient: MetricsClient | null = null;
  private modelsClient: ModelsClient | null = null;
  private tagsClient: TagsClient | null = null;
  private commentsClient: CommentsClient | null = null;
  private tasksClient: TasksClient | null = null;
  private jobsClient: JobsClient | null = null;
  private annotationsClient: AnnotationsClient | null = null;
  private sourcesClient: SourcesClient | null = null;
  private recycleClient: RecycleClient | null = null;
  private toolsClient: ToolsClient | null = null;
  private telemetryClient: TelemetryClient | null = null;
  private garakClient: GarakClient | null = null;
  private owaspClient: OwaspClient | null = null;
  private importClient: ImportClient | null = null;
  private filesClient: FilesClient | null = null;
  private featuresClient: FeaturesClient | null = null;
  private notificationsClient: NotificationsClient | null = null;
  private usageClient: UsageClient | null = null;
  private permissionsClient: PermissionsClient | null = null;
  private architectClient: ArchitectClient | null = null;
  private parametersClient: ParametersClient | null = null;
  private preflightClient: PreflightClient | null = null;
  private resolveClient: ResolveClient | null = null;

  /**
   * @param sessionToken The user's session token. Server-side callers pass one
   *   so `BaseApiClient` can attach `Authorization` when calling the backend
   *   directly. Client-side callers should omit it — client requests go
   *   through the same-origin `/api/backend` proxy, which injects the header
   *   itself; a token passed here is never attached to a browser fetch (see
   *   `BaseApiClient.buildAuthHeaders()`).
   * @param projectId Optional active project id. Pass this on the server (where the
   *   `rh_active_project_id` cookie is not readable via `document.cookie`) so that
   *   server-rendered fetches carry the `X-Project-Id` scope. On the client it can be
   *   omitted — the clients fall back to the cookie.
   */
  constructor(sessionToken?: string, projectId?: string) {
    this.sessionToken = sessionToken;
    this.projectId = projectId;
  }

  /** Same credentials, requests scoped to `projectId` instead of the active project. */
  forProject(projectId: string): ApiClientFactory {
    return new ApiClientFactory(this.sessionToken, projectId);
  }

  getExplorerClient(): ExplorerClient {
    if (!this.explorerClient) {
      this.explorerClient = new ExplorerClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.explorerClient;
  }

  getTestSetsClient(): TestSetsClient {
    return new TestSetsClient(this.sessionToken, undefined, this.projectId);
  }

  getTestsClient(): TestsClient {
    return new TestsClient(this.sessionToken, undefined, this.projectId);
  }

  getTokensClient(): TokensClient {
    return new TokensClient(this.sessionToken, undefined, this.projectId);
  }

  getOAuthClient(): OAuthClient {
    return new OAuthClient(this.sessionToken, undefined, this.projectId);
  }

  getDevSessionsClient(): DevSessionsClient {
    return new DevSessionsClient(this.sessionToken, undefined, this.projectId);
  }

  getServicesClient(): ServicesClient {
    return new ServicesClient(this.sessionToken, undefined, this.projectId);
  }

  getEndpointsClient(): EndpointsClient {
    return new EndpointsClient(this.sessionToken, undefined, this.projectId);
  }

  getOrganizationsClient(): OrganizationsClient {
    return new OrganizationsClient(
      this.sessionToken,
      undefined,
      this.projectId
    );
  }

  getUsersClient(): UsersClient {
    return new UsersClient(this.sessionToken, undefined, this.projectId);
  }

  getProjectsClient(): ProjectsClient {
    return new ProjectsClient(this.sessionToken, undefined, this.projectId);
  }

  getTestRunsClient(): TestRunsClient {
    return new TestRunsClient(this.sessionToken, undefined, this.projectId);
  }

  getTestConfigurationsClient(): TestConfigurationsClient {
    return new TestConfigurationsClient(
      this.sessionToken,
      undefined,
      this.projectId
    );
  }

  getTestRunSchedulesClient(): TestRunSchedulesClient {
    return new TestRunSchedulesClient(
      this.sessionToken,
      undefined,
      this.projectId
    );
  }

  getPromptsClient(): PromptsClient {
    return new PromptsClient(this.sessionToken, undefined, this.projectId);
  }

  getStatusClient(): StatusClient {
    return new StatusClient(this.sessionToken, undefined, this.projectId);
  }

  getRequirementClient(): RequirementClient {
    return new RequirementClient(this.sessionToken, undefined, this.projectId);
  }

  getReportsClient(): ReportsClient {
    return new ReportsClient(this.sessionToken, undefined, this.projectId);
  }

  getInsightsClient(): InsightsClient {
    return new InsightsClient(this.sessionToken, undefined, this.projectId);
  }

  getTopicClient(): TopicClient {
    return new TopicClient(this.sessionToken, undefined, this.projectId);
  }

  getCategoryClient(): CategoryClient {
    return new CategoryClient(this.sessionToken, undefined, this.projectId);
  }

  getTypeLookupClient(): TypeLookupClient {
    return new TypeLookupClient(this.sessionToken, undefined, this.projectId);
  }

  getTestResultsClient(): TestResultsClient {
    return new TestResultsClient(this.sessionToken, undefined, this.projectId);
  }

  getMetricsClient(): MetricsClient {
    if (!this.metricsClient) {
      this.metricsClient = new MetricsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.metricsClient;
  }

  getSavedTargetsClient(): SavedTargetsClient {
    return new SavedTargetsClient(this.sessionToken, undefined, this.projectId);
  }

  /** Experimental — see metric-tuning-client.ts. */
  getMetricTuningClient(): MetricTuningClient {
    return new MetricTuningClient(this.sessionToken, undefined, this.projectId);
  }

  getModelsClient(): ModelsClient {
    if (!this.modelsClient) {
      this.modelsClient = new ModelsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.modelsClient;
  }

  getTagsClient(): TagsClient {
    if (!this.tagsClient) {
      this.tagsClient = new TagsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.tagsClient;
  }

  getCommentsClient(): CommentsClient {
    if (!this.commentsClient) {
      this.commentsClient = new CommentsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.commentsClient;
  }

  getTasksClient(): TasksClient {
    if (!this.tasksClient) {
      this.tasksClient = new TasksClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.tasksClient;
  }

  getJobsClient(): JobsClient {
    if (!this.jobsClient) {
      this.jobsClient = new JobsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.jobsClient;
  }

  getAnnotationsClient(): AnnotationsClient {
    if (!this.annotationsClient) {
      this.annotationsClient = new AnnotationsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.annotationsClient;
  }

  getSourcesClient(): SourcesClient {
    if (!this.sourcesClient) {
      this.sourcesClient = new SourcesClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.sourcesClient;
  }

  getRecycleClient(): RecycleClient {
    if (!this.recycleClient) {
      this.recycleClient = new RecycleClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.recycleClient;
  }

  getToolsClient(): ToolsClient {
    if (!this.toolsClient) {
      this.toolsClient = new ToolsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.toolsClient;
  }

  getTelemetryClient(): TelemetryClient {
    if (!this.telemetryClient) {
      this.telemetryClient = new TelemetryClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.telemetryClient;
  }

  getGarakClient(): GarakClient {
    if (!this.garakClient) {
      this.garakClient = new GarakClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.garakClient;
  }

  getOwaspClient(): OwaspClient {
    if (!this.owaspClient) {
      this.owaspClient = new OwaspClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.owaspClient;
  }

  getImportClient(): ImportClient {
    if (!this.importClient) {
      this.importClient = new ImportClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.importClient;
  }

  getFilesClient(): FilesClient {
    if (!this.filesClient) {
      this.filesClient = new FilesClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.filesClient;
  }

  getFeaturesClient(): FeaturesClient {
    if (!this.featuresClient) {
      this.featuresClient = new FeaturesClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.featuresClient;
  }

  getNotificationsClient(): NotificationsClient {
    if (!this.notificationsClient) {
      this.notificationsClient = new NotificationsClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.notificationsClient;
  }

  getUsageClient(): UsageClient {
    if (!this.usageClient) {
      this.usageClient = new UsageClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.usageClient;
  }

  getPermissionsClient(): PermissionsClient {
    if (!this.permissionsClient) {
      this.permissionsClient = new PermissionsClient(this.sessionToken);
    }
    return this.permissionsClient;
  }

  getArchitectClient(): ArchitectClient {
    if (!this.architectClient) {
      this.architectClient = new ArchitectClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.architectClient;
  }

  getParametersClient(): ParametersClient {
    if (!this.parametersClient) {
      this.parametersClient = new ParametersClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.parametersClient;
  }

  getPreflightClient(): PreflightClient {
    if (!this.preflightClient) {
      this.preflightClient = new PreflightClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.preflightClient;
  }

  getResolveClient(): ResolveClient {
    if (!this.resolveClient) {
      this.resolveClient = new ResolveClient(
        this.sessionToken,
        undefined,
        this.projectId
      );
    }
    return this.resolveClient;
  }
}

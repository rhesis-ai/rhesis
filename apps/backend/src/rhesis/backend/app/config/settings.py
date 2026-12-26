import logging
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

from pydantic import AnyHttpUrl, Field, TypeAdapter, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

POSTGRES_DRIVER = "postgresql+psycopg"


class DatabaseSettings(BaseSettings):
    """Database configuration built from component environment variables.

    Runtime (app) URL uses APP_DB_USER / APP_DB_PASS.
    Migration (admin) URL uses ADMIN_DB_USER / ADMIN_DB_PASS, falling back to
    the app credentials when the admin vars are not set (single-role setups).
    Migration-only jobs may omit APP_DB_* when ADMIN_DB_* is set.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    driver: str = Field(default=POSTGRES_DRIVER, alias="DB_DRIVER")
    host: str = Field(default="localhost", alias="DB_HOST")
    port: int = Field(default=5432, alias="DB_PORT")
    name: str = Field(default="rhesis-db", alias="DB_NAME")

    app_user: str | None = Field(default=None, alias="APP_DB_USER")
    app_password: str | None = Field(default=None, alias="APP_DB_PASS")
    admin_user: str | None = Field(default=None, alias="ADMIN_DB_USER")
    admin_password: str | None = Field(default=None, alias="ADMIN_DB_PASS")

    # Read replica for read-only endpoints (e.g. the CNPG ``-ro`` Service).
    # A full URL wins; otherwise the host/port override reuses the app credentials.
    # Unset means read endpoints fall back to the primary URL.
    read_url: str | None = Field(default=None, alias="DB_READ_URL")
    read_host: str | None = Field(default=None, alias="DB_READ_HOST")
    read_port: int | None = Field(default=None, alias="DB_READ_PORT")

    @field_validator("driver")
    @classmethod
    def _name_the_postgres_driver(cls, value: str) -> str:
        # A bare "postgresql", as existing env files have it, picks a driver by
        # SQLAlchemy version; name the installed one.
        if value == "postgresql":
            return POSTGRES_DRIVER
        return value

    @model_validator(mode="after")
    def _validate_credentials(self) -> "DatabaseSettings":
        if self.app_user is not None and self.app_password is None:
            raise ValueError("APP_DB_USER is set but APP_DB_PASS is missing")
        if self.admin_user is not None and self.admin_password is None:
            raise ValueError("ADMIN_DB_USER is set but ADMIN_DB_PASS is missing")
        return self

    @field_validator("read_url")
    @classmethod
    def _name_read_url_driver(cls, value: str | None) -> str | None:
        if not value:
            return value
        for scheme in ("postgresql://", "postgres://"):
            if value.startswith(scheme):
                return f"{POSTGRES_DRIVER}://{value.split('://', 1)[1]}"
        return value

    def _build_url(
        self,
        user: str,
        password: str,
        *,
        host: str | None = None,
        port: int | None = None,
    ) -> str:
        # Not quote_plus: it writes a space as "+", which SQLAlchemy reads back as "+".
        user_q = quote(user, safe="")
        pw_q = quote(password, safe="")
        target_host = host or self.host
        target_port = port or self.port
        if target_host.startswith("/"):
            return f"{self.driver}://{user_q}:{pw_q}@/{self.name}?host={target_host}"
        return f"{self.driver}://{user_q}:{pw_q}@{target_host}:{target_port}/{self.name}"

    @property
    def app_url(self) -> str:
        if self.app_user is None or self.app_password is None:
            raise ValueError("APP_DB_USER and APP_DB_PASS are required for runtime database access")
        return self._build_url(self.app_user, self.app_password)

    @property
    def admin_url(self) -> str:
        if self.admin_user is not None and self.admin_password is not None:
            return self._build_url(self.admin_user, self.admin_password)
        if self.app_user is not None and self.app_password is not None:
            return self._build_url(self.app_user, self.app_password)
        raise ValueError("No database credentials configured (set ADMIN_DB_* or APP_DB_*)")

    @property
    def read_app_url(self) -> str | None:
        """Replica URL for read-only sessions, or ``None`` to use the primary."""
        if self.read_url:
            return self.read_url
        if not self.read_host:
            return None
        if self.app_user is None or self.app_password is None:
            raise ValueError("DB_READ_HOST is set but APP_DB_USER/APP_DB_PASS are missing")
        return self._build_url(
            self.app_user,
            self.app_password,
            host=self.read_host,
            port=self.read_port,
        )


class FrontendSettings(BaseSettings):
    """Frontend application configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    url: str = Field(default="http://localhost:3000", alias="FRONTEND_URL")

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        TypeAdapter(AnyHttpUrl).validate_python(value)
        return value

    @property
    def cors_origins(self) -> list[str]:
        parsed_url = urlparse(self.url)
        return [f"{parsed_url.scheme}://{parsed_url.netloc}"]

    @property
    def allowed_domain(self) -> str:
        return urlparse(self.url).netloc

    @property
    def secure_cookies(self) -> bool:
        """The OAuth handshake cookie lives on the frontend origin, through the BFF."""
        return urlparse(self.url).scheme == "https"


class ApplicationSettings(BaseSettings):
    """General application runtime configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    quick_start: bool = Field(default=False, alias="QUICK_START")
    dev_mode: bool = Field(default=False, alias="DEV_MODE")
    usage_quotas_enabled: bool = Field(default=False, alias="USAGE_QUOTAS_ENABLED")
    # Shortest gap allowed between two runs of a test run schedule.
    schedule_min_interval_minutes: int = Field(
        default=60, ge=1, alias="SCHEDULE_MIN_INTERVAL_MINUTES"
    )
    # Off stops Beat from starting scheduled runs; schedules stay as they are.
    schedule_dispatch_enabled: bool = Field(default=True, alias="SCHEDULE_DISPATCH_ENABLED")
    # Platform-wide daily cap on what hosted models (our credentials) cost us, in USD.
    # Unset means no cap. See rhesis.backend.app.quota.hosted_spend.
    hosted_model_daily_budget_usd: float | None = Field(
        default=None, ge=0, alias="HOSTED_MODEL_DAILY_BUDGET_USD"
    )
    # Per-org daily cap within it, so one account can't use up the platform's day.
    hosted_model_org_daily_budget_usd: float | None = Field(
        default=None, ge=0, alias="HOSTED_MODEL_ORG_DAILY_BUDGET_USD"
    )
    # Per-minute throughput caps, in weighted tokens (output weighted by its price ratio).
    hosted_model_tokens_per_minute: int | None = Field(
        default=None, ge=0, alias="HOSTED_MODEL_TOKENS_PER_MINUTE"
    )
    hosted_model_org_tokens_per_minute: int | None = Field(
        default=None, ge=0, alias="HOSTED_MODEL_ORG_TOKENS_PER_MINUTE"
    )
    # Largest input one hosted call may send, in tokens.
    hosted_model_max_input_tokens: int = Field(
        default=200_000, ge=1, alias="HOSTED_MODEL_MAX_INPUT_TOKENS"
    )
    # Most output one hosted call may produce, in tokens, thinking included. Each call
    # reserves this much against the caps until it reports what it really used.
    hosted_model_max_output_tokens: int = Field(
        default=16_384, ge=1, alias="HOSTED_MODEL_MAX_OUTPUT_TOKENS"
    )
    backend_env: Literal["production", "development", "staging", "local"] = Field(
        default="development", alias="BACKEND_ENV"
    )
    # Google Cloud-specific environment variables set by Google Cloud runtimes.
    gcp_project: str | None = Field(default=None, alias="GCP_PROJECT")
    google_cloud_project: str | None = Field(default=None, alias="GOOGLE_CLOUD_PROJECT")
    cloud_run_service: str | None = Field(default=None, alias="K_SERVICE")
    cloud_run_revision: str | None = Field(default=None, alias="K_REVISION")
    json_logger_enabled: bool = Field(default=False, alias="JSON_LOGGER_ENABLED")
    enable_rhesis_key: bool = Field(default=False, alias="ENABLE_RHESIS_KEY")
    # Generates embeddings on save, for test-set and source graphs, and in explorer suggestions.
    embeddings_enabled: bool = Field(default=False, alias="EMBEDDINGS_ENABLED")
    # Unset means on for BACKEND_ENV=local/development, off for staging/production.
    outbound_allow_private_networks: bool | None = Field(
        default=None, alias="OUTBOUND_ALLOW_PRIVATE_NETWORKS"
    )

    @field_validator("backend_env", mode="before")
    @classmethod
    def normalize_environment_value(cls, value: str) -> str:
        return value.lower()

    @property
    def is_production(self) -> bool:
        return self.backend_env.lower() == "production"

    @property
    def is_development(self) -> bool:
        return not self.is_production

    @property
    def is_local(self) -> bool:
        """Whether the deployment runs in local/self-hosted mode (BACKEND_ENV=local)."""
        return self.backend_env == "local"

    @property
    def is_local_development(self) -> bool:
        """Local or development backend; ``is_development`` also covers staging."""
        return self.backend_env in ("local", "development")

    @property
    def allow_private_outbound(self) -> bool:
        """Whether tenant-supplied URLs may target loopback or private networks.

        Off by default outside local/development, so staging and production never
        reach loopback or private targets on their own. A self-host operator can
        still opt in with OUTBOUND_ALLOW_PRIVATE_NETWORKS to reach an on-prem IdP
        (issue #3188); the hosted platform leaves it unset.
        """
        if self.outbound_allow_private_networks is not None:
            return self.outbound_allow_private_networks
        return self.is_local_development

    @property
    def is_google_cloud(self) -> bool:
        return bool(self.cloud_run_service or self.cloud_run_revision)

    @property
    def quick_start_allowed_by_env(self) -> bool:
        """Whether process-level configuration permits Quick Start mode.

        This is the deployment-static portion of the Quick Start gate: it is
        fail-secure and returns False if QUICK_START is not explicitly enabled,
        if BACKEND_ENV is production, or if any Google Cloud signal is present.
        Deliberately independent of DEV_MODE: Quick Start must not imply hot
        reload, which slows the app down. Request-scoped signals (hostname,
        headers) are evaluated separately in
        ``rhesis.backend.app.utils.quick_start.is_quick_start_enabled``.
        """
        if not self.quick_start:
            return False
        if self.is_production:
            return False
        if self.is_google_cloud:
            return False
        if self.gcp_project or self.google_cloud_project:
            return False
        return True


class TelemetrySettings(BaseSettings):
    """OpenTelemetry export and deployment metadata configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    otlp_endpoint: str = Field(
        default="https://telemetry.rhesis.ai",
        alias="OTEL_EXPORTER_OTLP_ENDPOINT",
    )
    service_name: str = Field(default="rhesis", alias="OTEL_SERVICE_NAME")
    deployment_type: Literal["cloud", "self-hosted"] = Field(
        default="self-hosted", alias="OTEL_DEPLOYMENT_TYPE"
    )
    rhesis_telemetry_enabled: bool = Field(
        default=False,
        alias="OTEL_RHESIS_TELEMETRY_ENABLED",
    )

    @property
    def is_telemetry_enabled(self) -> bool:
        """Cloud is always on; self-hosted is opt-in via OTEL_RHESIS_TELEMETRY_ENABLED."""
        if self.deployment_type == "cloud":
            return True
        return self.rhesis_telemetry_enabled  # self-hosted


class LoggingSettings(BaseSettings):
    """Logging configuration and runtime environment detection."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    log_dir: str = Field(default="logs", alias="LOG_DIR")


class AuthSettings(BaseSettings):
    """Authentication provider and session configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    email_password_enabled: bool = Field(default=True, alias="AUTH_EMAIL_PASSWORD_ENABLED")
    registration_enabled: bool = Field(default=True, alias="AUTH_REGISTRATION_ENABLED")
    # Starts at "log" so we can measure the false-positive rate of the community
    # blocklist from logs for a week before it starts turning real users away.
    block_disposable_emails: Literal["off", "log", "enforce"] = Field(
        default="log",
        alias="AUTH_BLOCK_DISPOSABLE_EMAILS",
    )
    disposable_email_extra_domains: str = Field(
        default="",
        alias="AUTH_DISPOSABLE_EMAIL_EXTRA_DOMAINS",
    )
    google_client_id: str | None = Field(default=None, alias="GOOGLE_CLIENT_ID")
    google_client_secret: str | None = Field(default=None, alias="GOOGLE_CLIENT_SECRET")
    github_client_id: str | None = Field(default=None, alias="GH_CLIENT_ID")
    github_client_secret: str | None = Field(default=None, alias="GH_CLIENT_SECRET")
    default_sso_organization: str | None = Field(
        default=None, alias="AUTH_DEFAULT_SSO_ORGANIZATION"
    )
    session_secret_key: str = Field(alias="SESSION_SECRET_KEY")
    jwt_secret_key: str | None = Field(default=None, alias="JWT_SECRET_KEY")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_access_token_expire_minutes: int = Field(
        default=15,
        alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
    )
    # The API's public origin, the OAuth issuer. Unset, only loopback requests get one.
    public_api_url: str | None = Field(default=None, alias="RHESIS_PUBLIC_API_URL")

    @field_validator("public_api_url")
    @classmethod
    def _validate_public_api_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        TypeAdapter(AnyHttpUrl).validate_python(value)
        return value.rstrip("/")

    @field_validator("block_disposable_emails", mode="before")
    @classmethod
    def _normalize_mode(cls, value: object) -> object:
        """Lowercase the mode, and accept the boolean spelling this setting shipped as.

        An uppercase AUTH_BLOCK_DISPOSABLE_EMAILS=ENFORCE would otherwise fail
        Literal validation and take the whole app down at startup.
        """
        if isinstance(value, bool):
            return "enforce" if value else "off"
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes", "on"}:
                return "enforce"
            if lowered in {"false", "0", "no"}:
                return "off"
            return lowered
        return value

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def github_enabled(self) -> bool:
        return bool(self.github_client_id and self.github_client_secret)


class SecuritySettings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True)

    db_encryption_key: str = Field(alias="DB_ENCRYPTION_KEY")
    sso_encryption_key: str | None = Field(default=None, alias="SSO_ENCRYPTION_KEY")

    @field_validator("db_encryption_key")
    @classmethod
    def validate_encryption_key(cls, value: str) -> str:
        try:
            from cryptography.fernet import Fernet

            Fernet(value.encode())
        except Exception as exc:
            raise ValueError(
                "DB_ENCRYPTION_KEY is not a valid Fernet key. Generate one with: "
                'python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            ) from exc
        return value


def _encode_pasted_password(url: str, password: str) -> str:
    """Percent-encode ``password`` if it sits unencoded in ``url``'s userinfo."""
    scheme, sep, rest = url.partition("://")
    user, colon, tail = rest.partition(":")
    if not sep or not colon or not tail.startswith(f"{password}@"):
        return url
    return f"{scheme}://{user}:{quote(password, safe='')}{tail[len(password) :]}"


class RedisSettings(BaseSettings):
    """Redis broker configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    broker_url: str = Field(default="redis://localhost:6379/0", alias="BROKER_URL")
    broker_read_url: str | None = Field(default=None, alias="BROKER_READ_URL")
    result_backend: str = Field(
        default="redis://localhost:6379/1",
        alias="CELERY_RESULT_BACKEND",
    )
    password: str | None = Field(default=None, alias="REDIS_PASSWORD")

    @model_validator(mode="after")
    def _encode_password_in_urls(self) -> "RedisSettings":
        # The Helm chart builds these URLs by pasting the raw REDIS_PASSWORD in, and
        # Kubernetes can't encode it, so a password with @, / or # breaks the URL.
        for field in ("broker_url", "broker_read_url", "result_backend"):
            url = getattr(self, field)
            if url and self.password:
                setattr(self, field, _encode_pasted_password(url, self.password))
        return self


class StorageSettings(BaseSettings):
    """Object storage configuration.

    ``service_uri`` has no default on purpose. It used to default to
    ``file:///app/storage``, which is a *container* path — it only exists
    because docker-compose mounts a volume there. Running the backend directly
    on a host (the quick start's debug mode, or plain ``uvicorn``) inherited
    that default and every upload failed with a read-only-filesystem error from
    ``mkdir('/app')``. Unset now means ``local_storage_path``, which is
    writable anywhere; the container pins its own path in docker-compose, next
    to the volume mount that makes it real.

    ``local_storage_path`` comes from :func:`tempfile.gettempdir`, not a
    literal ``/tmp``. On Windows that literal resolves against the current
    drive (``C:\\tmp\\rhesis-files``), and creating a directory at the drive
    root normally needs elevation — so the backend could not write at all when
    run natively there. ``gettempdir()`` gives ``/tmp`` on POSIX and the user's
    own ``%TEMP%`` on Windows.

    Local storage is per-process, so any deployment running more than one
    replica must set a cloud URI (``gs://``, ``s3://``) — otherwise a file
    uploaded to one pod is a 404 on the next.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    service_uri: str | None = Field(default=None, alias="STORAGE_SERVICE_URI")
    service_account_key: str | None = Field(default=None, alias="STORAGE_SERVICE_ACCOUNT_KEY")
    # S3 only. Unset values fall through to botocore's default credential chain.
    endpoint: str | None = Field(default=None, alias="STORAGE_SERVICE_ENDPOINT")
    access_key: str | None = Field(default=None, alias="STORAGE_SERVICE_ACCESS_KEY")
    secret_key: str | None = Field(default=None, alias="STORAGE_SERVICE_SECRET_KEY")
    region: str | None = Field(default=None, alias="STORAGE_SERVICE_REGION")
    local_storage_path: str = Field(
        default_factory=lambda: str(Path(tempfile.gettempdir()) / "rhesis-files"),
        alias="LOCAL_STORAGE_PATH",
    )


class SMTPSettings(BaseSettings):
    """SMTP email delivery configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    host: str | None = Field(default=None, alias="SMTP_HOST")
    port: int = Field(default=587, alias="SMTP_PORT")
    user: str | None = Field(default=None, alias="SMTP_USER")
    password: str | None = Field(default=None, alias="SMTP_PASSWORD")
    from_email: str = Field(default="noreply@example.com", alias="FROM_EMAIL")
    # Where email templates load their logo, header wash, and web fonts from.
    # Must be publicly reachable — mail clients fetch these directly.
    asset_base_url: str = Field(default="https://rhesis.ai", alias="EMAIL_ASSET_BASE_URL")
    # The sending company's legal details at the foot of every email, one per line.
    # Unset, emails show a notice in its place: only the deployment's operator knows
    # who sends them.
    imprint: str | None = Field(default=None, alias="EMAIL_IMPRINT")


class ModelSettings(BaseSettings):
    """Default model configuration."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    generation_model: str = Field(
        default="rhesis/rhesis",
        alias="DEFAULT_GENERATION_MODEL",
    )
    evaluation_model: str = Field(
        default="rhesis/rhesis",
        alias="DEFAULT_EVALUATION_MODEL",
    )
    execution_model: str = Field(
        default="rhesis/rhesis",
        alias="DEFAULT_EXECUTION_MODEL",
    )
    embedding_model: str = Field(
        default="rhesis/rhesis-embedding",
        alias="DEFAULT_EMBEDDING_MODEL",
    )


class RhesisSettings(BaseSettings):
    """Rhesis platform API configuration for hosted models (not deployment callbacks)."""

    model_config = SettingsConfigDict(env_ignore_empty=True)

    base_url: str = Field(default="https://api.rhesis.ai", alias="RHESIS_BASE_URL")
    api_key: str | None = Field(default=None, alias="RHESIS_API_KEY")
    # The model Rhesis cloud serves the ``rhesis`` provider with, so a local instance prices
    # its calls. Keep the default in step with DEFAULT_*_MODEL in charts/rhesis/values-prd.yaml.
    cloud_model: str = Field(default="vertex_ai/gemini-3.1-flash-lite", alias="RHESIS_CLOUD_MODEL")


class JobRetentionSettings(BaseSettings):
    """The retention sweep that hard-deletes old ``job``/``activity_log`` rows.

    Disabled by default: a scheduled hard-delete is a deployment-owner
    decision, not something that should start running the moment this code
    ships. An operator opts in with ``JOB_RETENTION_ENABLED=true``.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    enabled: bool = Field(default=False, alias="JOB_RETENTION_ENABLED")
    retention_days: int = Field(default=90, alias="JOB_RETENTION_DAYS", gt=0)


class TraceRetentionSettings(BaseSettings):
    """Retention sweep for trace (span) rows, per-tier.

    Disabled by default. When enabled, the sweep hard-deletes traces past
    each org's tier-resolved retention window (``QuotaPolicy.trace_retention_days``).
    Starts in dry-run mode so the blast radius is visible before anything is
    actually deleted.

    ``TRACE_RETENTION_DAYS`` overrides the tier value for every org when set,
    useful for self-hosted deployments without the EE tier system.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    enabled: bool = Field(default=False, alias="TRACE_RETENTION_ENABLED")
    dry_run: bool = Field(default=True, alias="TRACE_RETENTION_DRY_RUN")
    override_days: int | None = Field(default=None, alias="TRACE_RETENTION_DAYS", gt=0)


class TraceIngestSettings(BaseSettings):
    """Limits on trace ingest (``/telemetry/traces`` and ``/telemetry/v1/traces``).

    Requests are admitted, validated and queued; workers store them. These caps
    keep a busy or hostile exporter from exhausting memory, worker threads, the
    queue or the database. Over a rate or capacity cap the API answers 429 or
    503 with ``Retry-After``, which OTLP exporters and the SDK retry.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    # Request size: on the wire, and after gunzip (a gzip bomb guard).
    max_body_bytes: int = Field(default=16 * 1024 * 1024, alias="TRACE_INGEST_MAX_BODY_BYTES", ge=1)
    max_decompressed_bytes: int = Field(
        default=32 * 1024 * 1024, alias="TRACE_INGEST_MAX_DECOMPRESSED_BYTES", ge=1
    )
    max_spans_per_request: int = Field(
        default=10_000, alias="TRACE_INGEST_MAX_SPANS_PER_REQUEST", ge=1
    )
    # Per span. Over-long string values are cut and listed in rhesis.truncated_attributes.
    max_attributes_per_span: int = Field(
        default=512, alias="TRACE_INGEST_MAX_ATTRIBUTES_PER_SPAN", ge=1
    )
    max_events_per_span: int = Field(default=512, alias="TRACE_INGEST_MAX_EVENTS_PER_SPAN", ge=1)
    max_attribute_chars: int = Field(
        default=128 * 1024, alias="TRACE_INGEST_MAX_ATTRIBUTE_CHARS", ge=1
    )
    # Per API process: requests being decoded at once, and their bytes in memory.
    max_concurrent_requests: int = Field(
        default=8, alias="TRACE_INGEST_MAX_CONCURRENT_REQUESTS", ge=1
    )
    max_inflight_bytes: int = Field(
        default=128 * 1024 * 1024, alias="TRACE_INGEST_MAX_INFLIGHT_BYTES", ge=1
    )
    # Per organization, across all API processes (Redis). 0 turns it off.
    org_bytes_per_minute: int = Field(
        default=1024 * 1024 * 1024, alias="TRACE_INGEST_ORG_BYTES_PER_MINUTE", ge=0
    )
    # Queued ingest jobs waiting for a worker. 0 turns the check off.
    max_queue_depth: int = Field(default=2_000, alias="TRACE_INGEST_MAX_QUEUE_DEPTH", ge=0)
    # Size of one queued message's spans (gzip, then base64); bigger requests are split by span.
    max_message_bytes: int = Field(
        default=4 * 1024 * 1024, alias="TRACE_INGEST_MAX_MESSAGE_BYTES", ge=1024
    )
    retry_after_seconds: int = Field(default=30, alias="TRACE_INGEST_RETRY_AFTER_SECONDS", ge=1)

    @model_validator(mode="after")
    def _one_gzip_request_fits(self) -> "TraceIngestSettings":
        # A gzip body holds its compressed bytes plus its decompressed allowance.
        needed = self.max_body_bytes + self.max_decompressed_bytes
        if self.max_inflight_bytes < needed:
            raise ValueError(
                f"TRACE_INGEST_MAX_INFLIGHT_BYTES ({self.max_inflight_bytes}) must be at least "
                f"TRACE_INGEST_MAX_BODY_BYTES + TRACE_INGEST_MAX_DECOMPRESSED_BYTES ({needed}), "
                "or no gzip request could be admitted"
            )
        return self


# A test's time limit is at least this long, and the endpoint's timeout plus the margin.
PER_TEST_TIMEOUT_FLOOR = 1800
PER_TEST_TIMEOUT_MARGIN = 300
# Time reserved for run wrap-up after metric evaluation.
RUN_WRAP_UP_MARGIN = 300
# The run limit before it followed the endpoint ceiling; kept as its lowest default.
RUN_TIME_LIMIT_FLOOR = 6600


class JobLimitSettings(BaseSettings):
    """Server-side ceilings on background work a request can ask for.

    Requests asking for more are clamped to these, not refused. The defaults sit
    at or above the values the platform itself uses.

    MAX_ENDPOINT_TIMEOUT is the one time ceiling an operator sets. MAX_PER_TEST_TIMEOUT
    and EXECUTION_TIME_LIMIT default to values derived from it, so the longest call an
    endpoint may make always fits in a test, and a test in a run.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True)

    # Maximum duration of an individual judge LLM call, in seconds
    judge_call_timeout: int = Field(default=300, gt=0, alias="JUDGE_CALL_TIMEOUT")

    # Total time budget shared by all metrics evaluating a single test
    evaluation_timeout: int = Field(default=600, gt=0, alias="EVALUATION_TIMEOUT")

    # Upper limit on project-level evaluation timeout overrides
    max_evaluation_timeout: int = Field(default=3600, gt=0, alias="MAX_EVALUATION_TIMEOUT")

    max_batch_concurrency: int = Field(default=50, alias="MAX_BATCH_CONCURRENCY", ge=1)
    # Longest timeout_seconds an endpoint may set.
    max_endpoint_timeout: int = Field(default=7200, alias="MAX_ENDPOINT_TIMEOUT", ge=1)
    # Unset or 0 derives it from max_endpoint_timeout (see _derive_time_ceilings).
    max_per_test_timeout: int = Field(default=0, alias="MAX_PER_TEST_TIMEOUT", ge=0)
    max_invoke_attempts: int = Field(default=10, alias="MAX_INVOKE_ATTEMPTS", ge=1)
    max_invoke_retry_wait: float = Field(default=300.0, alias="MAX_INVOKE_RETRY_WAIT", gt=0)
    max_recovery_rounds: int = Field(default=3, alias="MAX_RECOVERY_ROUNDS", ge=0)
    # Wall-clock limits enforced inside the job; Celery's own are inert on the thread pool.
    # Unset or 0 derives it from max_per_test_timeout.
    execution_time_limit: int = Field(default=0, alias="EXECUTION_TIME_LIMIT", ge=0)
    exploration_time_limit: int = Field(default=3600, alias="EXPLORATION_TIME_LIMIT", gt=0)
    # Test set generation, OWASP generation included.
    generation_time_limit: int = Field(default=7200, alias="GENERATION_TIME_LIMIT", gt=0)
    metric_tuning_time_limit: int = Field(default=3600, alias="METRIC_TUNING_TIME_LIMIT", gt=0)
    garak_sync_time_limit: int = Field(default=1800, alias="GARAK_SYNC_TIME_LIMIT", gt=0)
    # Queued or running heavy jobs per organization; 0 turns the cap off.
    max_active_jobs_per_org: int = Field(default=10, alias="MAX_ACTIVE_JOBS_PER_ORG", ge=0)
    # How long a local run waits for one probe read before recording it as failed.
    probe_timeout_s: float = Field(default=10.0, alias="RHESIS_PROBE_TIMEOUT_S", gt=0)

    @model_validator(mode="after")
    def _derive_time_ceilings(self) -> "JobLimitSettings":
        if not self.max_per_test_timeout:
            self.max_per_test_timeout = max(
                PER_TEST_TIMEOUT_FLOOR, self.max_endpoint_timeout + PER_TEST_TIMEOUT_MARGIN
            )
        if not self.execution_time_limit:
            self.execution_time_limit = max(
                RUN_TIME_LIMIT_FLOOR,
                self.max_per_test_timeout + self.evaluation_timeout + RUN_WRAP_UP_MARGIN,
            )
        # Explicit values can disagree; warn rather than refuse to start.
        if self.max_per_test_timeout < self.max_endpoint_timeout:
            logger.warning(
                f"MAX_PER_TEST_TIMEOUT ({self.max_per_test_timeout}s) is below "
                f"MAX_ENDPOINT_TIMEOUT ({self.max_endpoint_timeout}s): the slowest endpoints "
                "will be cut short by the per-test limit"
            )
        if self.execution_time_limit < self.max_per_test_timeout:
            logger.warning(
                f"EXECUTION_TIME_LIMIT ({self.execution_time_limit}s) is below "
                f"MAX_PER_TEST_TIMEOUT ({self.max_per_test_timeout}s): a run can stop "
                "before its slowest test finishes"
            )
        return self


@lru_cache
def get_database_settings() -> DatabaseSettings:
    return DatabaseSettings()


def get_read_database_url() -> str | None:
    return get_database_settings().read_app_url


@lru_cache
def get_frontend_settings() -> FrontendSettings:
    return FrontendSettings()  # pyright: ignore[reportCallIssue]


@lru_cache
def get_application_settings() -> ApplicationSettings:
    return ApplicationSettings()


@lru_cache
def get_logging_settings() -> LoggingSettings:
    return LoggingSettings()


@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()  # pyright: ignore[reportCallIssue]


@lru_cache
def get_security_settings() -> SecuritySettings:
    return SecuritySettings()  # pyright: ignore[reportCallIssue]


@lru_cache
def get_redis_settings() -> RedisSettings:
    return RedisSettings()


@lru_cache
def get_storage_settings() -> StorageSettings:
    return StorageSettings()


@lru_cache
def get_smtp_settings() -> SMTPSettings:
    return SMTPSettings()


@lru_cache
def get_model_settings() -> ModelSettings:
    return ModelSettings()


@lru_cache
def get_rhesis_settings() -> RhesisSettings:
    return RhesisSettings()


@lru_cache
def get_telemetry_settings() -> TelemetrySettings:
    return TelemetrySettings()


@lru_cache
def get_job_retention_settings() -> JobRetentionSettings:
    return JobRetentionSettings()


@lru_cache
def get_trace_retention_settings() -> TraceRetentionSettings:
    return TraceRetentionSettings()


@lru_cache
def get_job_limit_settings() -> JobLimitSettings:
    return JobLimitSettings()


@lru_cache
def get_trace_ingest_settings() -> TraceIngestSettings:
    return TraceIngestSettings()

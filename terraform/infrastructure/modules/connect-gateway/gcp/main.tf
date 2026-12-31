terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

# Registers this environment's GKE cluster with GKE Hub (Fleet) and creates
# dedicated, narrowly-scoped service accounts for rhesis-ee's CI workflows to
# reach it through Connect Gateway: license-ci-<env> (license issuance and
# minting) and enterprise-ci-<env> (the Rhesis Enterprise licensing registry,
# see the end of this file).
#
# Why this exists: dev/stg/prd clusters are private, with the API server
# reachable only from the WireGuard VPN CIDR (see modules/kubernetes/gcp's
# master_authorized_networks_config). GitHub-hosted runners aren't on that
# VPN, and self-hosted ARC runners (modules/arc-gha) are registered per-repo
# against rhesis-ai/rhesis specifically -- a workflow living in a different
# repo (e.g. rhesis-ee) can never have its jobs picked up by them. Connect
# Gateway proxies kubectl/gcloud calls over HTTPS using IAM auth instead of
# network-level access, so any CI identity holding roles/gkehub.gatewayReader
# can reach the cluster with a plain `gcloud container fleet memberships
# get-credentials` call -- no VPN, no self-hosted runner, from any repo.
#
# Once this is applied, the actual kubeconfig command is:
#   gcloud container fleet memberships get-credentials ${var.environment} \
#     --project=${var.project_id}
# followed by ordinary kubectl, authorized by whatever Kubernetes RBAC
# (Role/RoleBinding) already exists for the calling identity -- Connect
# Gateway only replaces *network* reachability, not authorization.
#
# The service account: an earlier version of this module took an existing
# service account email as an input and granted gatewayReader to it, with
# terraform-<env> passed in at the call site -- convenient (that identity
# already exists and is already what CI authenticates as for other things),
# but terraform-<env> holds roles/editor + roles/iam.securityAdmin +
# roles/resourcemanager.projectIamAdmin on the whole project (verified via
# `gcloud projects get-iam-policy`, identical across dev/stg/prd) --
# effectively full project control. The license workflows only ever need to
# create Jobs in one K8s namespace, read two Secret Manager entries, and run a
# Cloud Run Job -- so this module creates its own SA instead, scoped to exactly
# that.
resource "google_service_account" "license_ci" {
  project      = var.project_id
  account_id   = "license-ci-${var.environment}"
  display_name = "License issuance/mint CI (rhesis-ee)"
  description  = "Identity rhesis-ee's license-issue.yml / license-mint-selfhosted.yml federate to. Scoped to exactly what those workflows do -- see the roles granted alongside this resource."
}

# Keyless: a job exchanges its GitHub OIDC token for the account through the
# shared github-actions pool. The subject names the job's GitHub Environment, so
# each environment reaches only its own account.
resource "google_service_account_iam_member" "license_ci_federation" {
  service_account_id = google_service_account.license_ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${var.github_wif_pool_name}/subject/repo:${var.enterprise_repository}:environment:${var.environment}"
}

resource "google_project_service" "gkehub" {
  project            = var.project_id
  service            = "gkehub.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "connectgateway" {
  project            = var.project_id
  service            = "connectgateway.googleapis.com"
  disable_on_destroy = false
}

resource "google_gke_hub_membership" "cluster" {
  membership_id = var.environment
  project       = var.project_id
  location      = "global"

  endpoint {
    gke_cluster {
      resource_link = "//container.googleapis.com/${var.cluster_id}"
    }
  }

  depends_on = [google_project_service.gkehub]
}

# Reach the cluster via Connect Gateway. gatewayEditor (not Reader) is
# required because the workflow creates and deletes K8s resources (Secrets,
# Jobs). gatewayReader only includes gkehub.gateway.get, which proxies
# read-only kubectl calls; write operations (create/update/delete) need
# gkehub.gateway.post/put/patch/delete, which only gatewayEditor and
# gatewayAdmin carry. Confirmed: gatewayReader caused "(Forbidden): unknown"
# on kubectl create secret through Connect Gateway even though the K8s RBAC
# (SubjectAccessReview) returned allowed=true -- the gateway's own IAM
# check blocked the write before it reached the cluster.
#
# gkehub.viewer (below) is still needed for gkehub.memberships.list, which
# `gcloud container fleet memberships get-credentials` requires and neither
# gatewayReader nor gatewayEditor includes.
resource "google_project_iam_member" "ci_gateway_editor" {
  project = var.project_id
  role    = "roles/gkehub.gatewayEditor"
  member  = "serviceAccount:${google_service_account.license_ci.email}"

  depends_on = [google_project_service.connectgateway]
}

resource "google_project_iam_member" "ci_gkehub_viewer" {
  project = var.project_id
  role    = "roles/gkehub.viewer"
  member  = "serviceAccount:${google_service_account.license_ci.email}"

  depends_on = [google_project_service.connectgateway]
}

# Secret Manager access is scoped per-secret, not project-wide -- peqy
# correctly flagged an earlier version of this module granting
# roles/secretmanager.admin at the project level as still too broad a blast
# radius for an identity used by a different repository.
# The signing key + kid are managed entirely out-of-band (not Terraform
# resources anywhere in this repo -- `gcloud secrets create`/`versions add`,
# manually), so they're referenced here by their literal, predictable
# secret_id rather than a resource reference; that's fine, IAM bindings
# don't require the target to be Terraform-managed.
#
# Both secretAccessor AND viewer are needed, confirmed via a live run:
# secretAccessor only includes secretmanager.versions.access (reads the
# actual value, license-issue.yml's "Fetch signing key" step) -- it does
# NOT include secretmanager.secrets.get, which "Verify Secret Manager
# entries exist" needs for `gcloud secrets describe`. viewer covers
# secrets.get/list but not versions.access, so neither role alone is
# sufficient.
resource "google_secret_manager_secret_iam_member" "ci_read_private_key" {
  project   = var.project_id
  secret_id = "${var.environment}-rhesis-rhesis-license-private-key"
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.license_ci.email}"
}

resource "google_secret_manager_secret_iam_member" "ci_view_private_key" {
  project   = var.project_id
  secret_id = "${var.environment}-rhesis-rhesis-license-private-key"
  role      = "roles/secretmanager.viewer"
  member    = "serviceAccount:${google_service_account.license_ci.email}"
}

resource "google_secret_manager_secret_iam_member" "ci_read_kid" {
  project   = var.project_id
  secret_id = "${var.environment}-rhesis-rhesis-license-kid"
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.license_ci.email}"
}

resource "google_secret_manager_secret_iam_member" "ci_view_kid" {
  project   = var.project_id
  secret_id = "${var.environment}-rhesis-rhesis-license-kid"
  role      = "roles/secretmanager.viewer"
  member    = "serviceAccount:${google_service_account.license_ci.email}"
}

# license-mint-selfhosted.yml's destination secret. Pre-created here
# (Terraform-managed, no initial version -- the Cloud Run job writes the
# actual token at runtime) specifically so the CI identity never needs
# project-wide secretmanager.secrets.create: the workflow's own "Ensure
# destination secret exists" step already checks `gcloud secrets describe`
# first and only creates on a cache miss, so once this exists that branch is
# permanently a no-op.
resource "google_secret_manager_secret" "mint_destination" {
  project   = var.project_id
  secret_id = "${var.environment}-rhesis-selfhosted-license-mint"

  replication {
    auto {}
  }
}

# admin (not just accessor), scoped to this one Terraform-created secret --
# the workflow's "Ensure destination secret exists" step also calls
# `gcloud secrets add-iam-policy-binding` on every run (granting the Cloud
# Run job's runtime SA secretVersionAdder), which needs setIamPolicy. Bound
# at the secret level, not the project level, so this grants no access to
# any other secret.
resource "google_secret_manager_secret_iam_member" "ci_manage_mint_destination" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.mint_destination.secret_id
  role      = "roles/secretmanager.admin"
  member    = "serviceAccount:${google_service_account.license_ci.email}"
}

# Resolve the "latest" backend image tag (both workflows' "Resolve image
# tag" step) from Artifact Registry.
resource "google_project_iam_member" "ci_artifactregistry_reader" {
  project = var.project_id
  role    = "roles/artifactregistry.reader"
  member  = "serviceAccount:${google_service_account.license_ci.email}"
}

# license-mint-selfhosted.yml deploys/executes a Cloud Run Job.
resource "google_project_iam_member" "ci_run_developer" {
  project = var.project_id
  role    = "roles/run.developer"
  member  = "serviceAccount:${google_service_account.license_ci.email}"
}

# The mint Cloud Run Job sets no --service-account, so it runs as the
# project's default compute SA -- deploying a job that will run as a given
# SA requires the deployer to hold serviceAccountUser on that SA specifically
# (scoped to the one resource, not roles/iam.serviceAccountUser at the
# project level, which would let this identity act as *any* SA in the
# project).
data "google_project" "this" {
  project_id = var.project_id
}

resource "google_service_account_iam_member" "ci_act_as_default_compute" {
  service_account_id = "projects/${var.project_id}/serviceAccounts/${data.google_project.this.number}-compute@developer.gserviceaccount.com"
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.license_ci.email}"
}

# rhesis-ee's Rhesis Enterprise back office (customers, subscriptions, license
# grants) has its own identity, separate from license-ci: its workflows run
# under an ungated GitHub Environment (routine bookkeeping shouldn't wait for
# prd reviewers), so it must not be able to read the signing key or touch
# the "rhesis" namespace. It can only reach the cluster through Connect Gateway,
# where its RoleBinding (kubernetes/clusters/<env>/rhesis-enterprise/
# runner-rbac.yaml) lets it run Jobs in the "rhesis-enterprise" namespace,
# which holds nothing but the registry's credentials; and push its CLI image.
resource "google_service_account" "enterprise_ci" {
  project      = var.project_id
  account_id   = "enterprise-ci-${var.environment}"
  display_name = "Rhesis Enterprise registry CI (rhesis-ee)"
  description  = "Identity rhesis-ee's enterprise-*.yml workflows federate to from GitHub Environment enterprise-<env>. Connect Gateway + its own namespace + its image repository only; no Secret Manager access."
}

resource "google_service_account_iam_member" "enterprise_ci_federation" {
  service_account_id = google_service_account.enterprise_ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${var.github_wif_pool_name}/subject/repo:${var.enterprise_repository}:environment:enterprise-${var.environment}"
}

resource "google_project_iam_member" "enterprise_ci_gateway_editor" {
  project = var.project_id
  role    = "roles/gkehub.gatewayEditor"
  member  = "serviceAccount:${google_service_account.enterprise_ci.email}"

  depends_on = [google_project_service.connectgateway]
}

resource "google_project_iam_member" "enterprise_ci_gkehub_viewer" {
  project = var.project_id
  role    = "roles/gkehub.viewer"
  member  = "serviceAccount:${google_service_account.enterprise_ci.email}"

  depends_on = [google_project_service.connectgateway]
}

# The rhesis-enterprise CLI image gets a dedicated repository, so pushing it
# needs no write access to the "rhesis" repository the backend images live in.
# GKE nodes pull it through their project-level artifactregistry.reader
# (modules/kubernetes/gcp/service_account.tf).
resource "google_artifact_registry_repository" "enterprise" {
  project       = var.project_id
  location      = var.registry_location
  repository_id = "rhesis-enterprise"
  format        = "DOCKER"
  description   = "rhesis-ee's rhesis-enterprise CLI image (licensing registry)."

  # Every build is pushed as :<sha> and :latest; keep the last 20 builds.
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 20
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "2592000s"
    }
  }
}

resource "google_artifact_registry_repository_iam_member" "enterprise_ci_writer" {
  project    = var.project_id
  location   = google_artifact_registry_repository.enterprise.location
  repository = google_artifact_registry_repository.enterprise.repository_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.enterprise_ci.email}"
}

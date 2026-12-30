resource "google_service_account" "cluster" {
  account_id   = "gke-${var.environment}"
  display_name = "GKE ${var.environment} cluster service account"
  project      = var.project_id
}

resource "google_project_iam_member" "cluster_logging" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.cluster.email}"
}

resource "google_project_iam_member" "cluster_monitoring_metric" {
  project = var.project_id
  role    = "roles/monitoring.metricWriter"
  member  = "serviceAccount:${google_service_account.cluster.email}"
}

resource "google_project_iam_member" "cluster_monitoring_viewer" {
  project = var.project_id
  role    = "roles/monitoring.viewer"
  member  = "serviceAccount:${google_service_account.cluster.email}"
}

resource "google_project_iam_member" "cluster_artifact_registry" {
  project = var.project_id
  role    = "roles/artifactregistry.reader"
  member  = "serviceAccount:${google_service_account.cluster.email}"
}

# The code runner's nodes only write logs and metrics, and pull images.
resource "google_service_account" "code_runner_nodes" {
  count = var.code_runner_pool == null ? 0 : 1

  account_id   = "gke-code-runner-${var.environment}"
  display_name = "GKE ${var.environment} code runner node service account"
  project      = var.project_id
}

resource "google_project_iam_member" "code_runner_nodes" {
  for_each = var.code_runner_pool == null ? toset([]) : toset(["roles/logging.logWriter", "roles/monitoring.metricWriter"])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.code_runner_nodes[0].email}"
}

resource "google_artifact_registry_repository_iam_member" "code_runner_nodes" {
  count = var.code_runner_pool == null ? 0 : 1

  project    = var.project_id
  location   = "europe-west4"
  repository = "rhesis"
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.code_runner_nodes[0].email}"
}

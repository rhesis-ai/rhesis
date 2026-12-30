resource "google_container_node_pool" "primary" {
  name     = "primary-${var.environment}"
  location = var.region
  cluster  = google_container_cluster.cluster.name
  project  = var.project_id

  autoscaling {
    min_node_count = var.min_node_count
    max_node_count = var.max_node_count
  }

  node_config {
    machine_type    = var.machine_type
    disk_size_gb    = var.disk_size_gb
    disk_type       = var.disk_type
    service_account = google_service_account.cluster.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    tags            = ["gke-${var.environment}"]

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}

# Nodes for the code runner only: the taint keeps every other workload off them.
resource "google_container_node_pool" "code_runner" {
  count = var.code_runner_pool == null ? 0 : 1

  name     = "code-runner-${var.environment}"
  location = var.region
  cluster  = google_container_cluster.cluster.name
  project  = var.project_id

  # location_policy ANY needs 0 here. The first node starts when a code runner pod needs one;
  # from then on the pool keeps total_min_node_count.
  initial_node_count = 0

  # Totals across zones: min_node_count = 1 would mean one node in every zone.
  autoscaling {
    total_min_node_count = var.code_runner_pool.total_min_nodes
    total_max_node_count = var.code_runner_pool.total_max_nodes
    location_policy      = "ANY"
  }

  node_config {
    machine_type    = var.code_runner_pool.machine_type
    disk_size_gb    = var.disk_size_gb
    disk_type       = var.disk_type
    service_account = google_service_account.code_runner_nodes[0].email
    oauth_scopes = [
      "https://www.googleapis.com/auth/logging.write",
      "https://www.googleapis.com/auth/monitoring",
      # Pulling images
      "https://www.googleapis.com/auth/devstorage.read_only",
    ]
    # The cluster's firewall rules select nodes by this tag.
    tags = ["gke-${var.environment}"]

    labels = {
      "rhesis.ai/code-runner" = "true"
    }

    taint {
      key    = "rhesis.ai/code-runner"
      value  = "true"
      effect = "NO_SCHEDULE"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }

  depends_on = [
    google_project_iam_member.code_runner_nodes,
    google_artifact_registry_repository_iam_member.code_runner_nodes,
  ]
}

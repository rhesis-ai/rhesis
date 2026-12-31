variable "project_id" {
  description = "GCP project ID for the target environment."
  type        = string
}

variable "environment" {
  description = "Environment name (dev, stg, prd). Used as the Fleet membership ID."
  type        = string
  validation {
    condition     = contains(["dev", "stg", "prd"], var.environment)
    error_message = "Environment must be one of: dev, stg, prd."
  }
}

variable "cluster_id" {
  description = <<-EOT
    Full resource ID of the GKE cluster to register, in the form
    "projects/{project}/locations/{location}/clusters/{name}" -- this is
    exactly what `google_container_cluster.cluster.id` (module.gke_<env>.cluster_id)
    returns.
  EOT
  type        = string
}

variable "registry_location" {
  description = "Artifact Registry location of the rhesis-enterprise image repository."
  type        = string
  default     = "europe-west4"
}

variable "github_wif_pool_name" {
  description = "Resource name of the shared GitHub Actions pool (envs/wireguard output github_wif_pool_name)."
  type        = string
}

variable "enterprise_repository" {
  description = "GitHub repository whose environments may use the accounts, as owner/name."
  type        = string
  default     = "rhesis-ai/rhesis-ee"
}

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

# The GitHub Actions OIDC pool every CI identity in this repo
# (terraform-<env>, deploy-ci-<env>) and in rhesis-ee (license-ci-<env>,
# enterprise-ci-<env>) federates through. It predates this module: it was created by
# hand and is adopted by the import blocks in envs/wireguard/main.tf.
#
# The provider only accepts tokens minted for var.repositories, and for the main
# branch of var.main_only_repositories. Being accepted grants nothing: each
# service account names who may use it in its own workloadIdentityUser binding.
resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github-actions"
  display_name              = "GitHub Actions Pool"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub OIDC"

  attribute_condition = join(" || ", concat(
    [for repository in var.repositories : "assertion.repository == '${repository}'"],
    [for repository in var.main_only_repositories :
    "(assertion.repository == '${repository}' && assertion.ref == 'refs/heads/main')"],
  ))
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

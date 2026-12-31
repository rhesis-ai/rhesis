output "membership_name" {
  description = "Fleet membership resource name (for reference in docs/kubeconfig commands)."
  value       = google_gke_hub_membership.cluster.name
}

output "membership_id" {
  description = "Fleet membership ID -- matches the environment name, used as the CLUSTER arg to `gcloud container fleet memberships get-credentials`."
  value       = google_gke_hub_membership.cluster.membership_id
}

output "ci_service_account_email" {
  description = "Email of the dedicated license-ci-<env> service account. Bind this (not terraform-<env>) as the RoleBinding subject in kubernetes/clusters/<env>/rhesis/license-issuer-rbac.yaml. rhesis-ee's GitHub Environment <env> federates to it."
  value       = google_service_account.license_ci.email
}

output "enterprise_ci_service_account_email" {
  description = "Email of the enterprise-ci-<env> service account: the RoleBinding subject in kubernetes/clusters/<env>/rhesis-enterprise/runner-rbac.yaml. rhesis-ee's GitHub Environment enterprise-<env> federates to it."
  value       = google_service_account.enterprise_ci.email
}

output "enterprise_registry_repository" {
  description = "Artifact Registry repository holding rhesis-ee's rhesis-enterprise image."
  value       = google_artifact_registry_repository.enterprise.id
}

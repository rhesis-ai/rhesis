variable "project_id" {
  description = "Project that owns the pool (the admin project)."
  type        = string
}

variable "repositories" {
  description = "GitHub repositories whose tokens the provider accepts from any branch, as owner/name."
  type        = list(string)
  default     = ["rhesis-ai/rhesis", "rhesis-ai/rhesis-gitops"]
}

variable "main_only_repositories" {
  description = "Other GitHub repositories whose tokens the provider accepts, only from their main branch, as owner/name."
  type        = list(string)
  default     = ["rhesis-ai/rhesis-ee"]
}

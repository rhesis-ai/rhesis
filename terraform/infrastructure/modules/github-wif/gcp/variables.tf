variable "project_id" {
  description = "Project that owns the pool (the admin project)."
  type        = string
}

variable "repository" {
  description = "The GitHub repository whose tokens the provider accepts from any branch, as owner/name."
  type        = string
  default     = "rhesis-ai/rhesis"
}

variable "main_only_repositories" {
  description = "Other GitHub repositories whose tokens the provider accepts, only from their main branch, as owner/name."
  type        = list(string)
  default     = ["rhesis-ai/rhesis-ee"]
}

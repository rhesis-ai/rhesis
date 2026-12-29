variable "project_id" {
  description = "GCP project ID"
  type        = string
}

variable "environment" {
  description = "Environment name (dev, staging, prod)"
  type        = string
}

variable "region" {
  description = "GCP region"
  type        = string
}

variable "vpc_name" {
  description = "VPC name (from network module)"
  type        = string
}

variable "nodes_subnet_self_link" {
  description = "Self link of the nodes subnet (from network module)"
  type        = string
}

variable "master_cidr" {
  description = "CIDR for GKE control plane (must match network module master subnet)"
  type        = string
  validation {
    condition     = can(cidrhost(var.master_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.2.4.0/28)."
  }
}

variable "node_cidr" {
  description = "CIDR for worker nodes (for firewall rules)"
  type        = string
  validation {
    condition     = can(cidrhost(var.node_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.2.0.0/23)."
  }
}

variable "pod_cidr" {
  description = "CIDR for pods (for firewall rules)"
  type        = string
  validation {
    condition     = can(cidrhost(var.pod_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.3.0.0/17)."
  }
}

variable "service_cidr" {
  description = "CIDR for services (for firewall rules)"
  type        = string
  validation {
    condition     = can(cidrhost(var.service_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.3.128.0/20)."
  }
}

variable "pod_range_name" {
  description = "Secondary range name for pods in the nodes subnet"
  type        = string
  default     = "pods"
}

variable "service_range_name" {
  description = "Secondary range name for services in the nodes subnet"
  type        = string
  default     = "services"
}

variable "wireguard_cidr" {
  description = "WireGuard VPN CIDR for master authorized networks"
  type        = string
  validation {
    condition     = can(cidrhost(var.wireguard_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.0.0.0/24)."
  }
}

variable "extra_authorized_cidrs" {
  description = "Additional CIDRs allowed to access the GKE master (e.g. WireGuard server env NIC IPs)"
  type        = list(string)
  default     = []
}

variable "enable_private_endpoint" {
  description = "Disable public GKE master endpoint. false = public endpoint locked to master_authorized_networks."
  type        = bool
  default     = true
}

variable "release_channel" {
  description = "GKE release channel (STABLE, REGULAR, RAPID)"
  type        = string
  default     = "STABLE"
}

variable "monitoring_enable_components" {
  description = <<-EOT
    GKE metrics sent to Cloud Monitoring. SYSTEM_COMPONENTS only by default: the in-cluster
    kube-prometheus-stack is the source of truth, so adding POD/CADVISOR/KUBELET/DCGM here
    pays Cloud Monitoring per sample for data we already collect ourselves.
  EOT
  type        = list(string)
  default     = ["SYSTEM_COMPONENTS"]
}

variable "enable_managed_prometheus" {
  description = "Run Google Managed Prometheus. Off: kube-prometheus-stack already covers this in-cluster, and running both bills twice for the same samples."
  type        = bool
  default     = false
}

variable "logging_enable_components" {
  description = "Log sources sent to Cloud Logging"
  type        = list(string)
  default     = ["SYSTEM_COMPONENTS", "WORKLOADS"]
}

variable "machine_type" {
  description = "GCE machine type for node pool"
  type        = string
  default     = "e2-medium"
}

variable "min_node_count" {
  description = "Minimum number of nodes in the pool"
  type        = number
  default     = 1
}

variable "max_node_count" {
  description = "Maximum number of nodes in the pool"
  type        = number
  default     = 3
}

variable "disk_size_gb" {
  description = "Size of the disk attached to each node (GB)"
  type        = number
  default     = 50
}

variable "disk_type" {
  description = "Type of the disk attached to each node"
  type        = string
  default     = "pd-standard"
}

variable "enable_network_policy" {
  description = "Enforce Kubernetes NetworkPolicy objects with Calico. Changing this on an existing cluster recreates its nodes."
  type        = bool
  default     = false
}

variable "code_runner_pool" {
  description = "Separate, tainted node pool for the code runner. Node counts are totals across all zones. null = no pool; the code runner then shares the primary pool."
  type = object({
    machine_type    = optional(string, "e2-standard-2")
    total_min_nodes = number
    total_max_nodes = number
  })
  default = null
  validation {
    condition = var.code_runner_pool == null ? true : (
      var.code_runner_pool.total_min_nodes >= 0 &&
      var.code_runner_pool.total_max_nodes >= 1 &&
      var.code_runner_pool.total_min_nodes <= var.code_runner_pool.total_max_nodes
    )
    error_message = "total_min_nodes must be 0 or more, and total_max_nodes at least 1 and no smaller than total_min_nodes."
  }
}

variable "deletion_protection" {
  description = "Enable deletion protection on the cluster"
  type        = bool
  default     = false
}

variable "enable_public_ingress_firewall" {
  description = "Allow inbound tcp:80,443 to GKE nodes for a public-facing ingress-nginx-external LoadBalancer. Off by default; enable per-environment once that environment actually exposes a service publicly."
  type        = bool
  default     = false
}

variable "public_ingress_source_ranges" {
  description = "Source ranges allowed to reach the public ingress on tcp:80,443. Pass Cloudflare's live edge ranges here (via the cloudflare_ip_ranges data source in the calling root module) if the DNS record is Proxied (orange-cloud) in Cloudflare — otherwise real visitor traffic won't come from these ranges and will be blocked. Note: Cloudflare's edge ranges are shared across all their customers; this blocks arbitrary direct-to-origin traffic (defense-in-depth) but does not cryptographically authenticate that requests came from our Cloudflare zone. If strict origin authentication is needed later, Authenticated Origin Pulls (mTLS) or an ingress-nginx secret header should be used."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

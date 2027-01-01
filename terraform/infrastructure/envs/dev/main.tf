# Standalone Dev network (no peering). For full deploy with peerings run from infrastructure/

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.0"
    }
    null = {
      source  = "hashicorp/null"
      version = "~> 3.0"
    }
  }
  backend "gcs" {
    prefix = "terraform/infrastructure/envs/dev"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Read WireGuard server's reserved external IP from its Terraform state.
data "terraform_remote_state" "wireguard" {
  backend = "gcs"
  config = {
    bucket = var.state_bucket
    prefix = "terraform/infrastructure/envs/wireguard"
  }
}

module "dev" {
  source = "../../modules/network/gcp"

  project_id         = var.project_id
  environment        = "dev"
  region             = var.region
  network_cidr       = local.cidrs.dev.network
  create_gke_subnets = true
  node_cidr          = local.cidrs.dev.nodes
  ilb_cidr           = local.cidrs.dev.ilb
  master_cidr        = local.cidrs.dev.master
  pod_cidr           = local.cidrs.dev.pods
  service_cidr       = local.cidrs.dev.services
}

module "gke_dev" {
  source = "../../modules/kubernetes/gcp"

  project_id             = var.project_id
  environment            = "dev"
  region                 = var.region
  vpc_name               = module.dev.vpc_name
  nodes_subnet_self_link = module.dev.subnet_self_links["nodes"]
  master_cidr            = local.cidrs.dev.master
  node_cidr              = local.cidrs.dev.nodes
  pod_cidr               = local.cidrs.dev.pods
  service_cidr           = local.cidrs.dev.services
  wireguard_cidr         = local.cidrs.wireguard.network
  # e2-medium (~940m allocatable CPU/node) cannot fit the rhesis stack (~1400m requests)
  # plus platform DaemonSets; causes OOM, probe timeouts, and failed scale-up.
  #
  # min_node_count is PER ZONE on a regional cluster, so 1 already floors this at 3 nodes,
  # one per zone. That satisfies the "don't let the autoscaler pack everything onto one VM"
  # concern this was previously raised to 2 for, while 2 would mean a 6-node floor. Keeping
  # a node in every zone is also what lets pods with zonal persistent disks reschedule.
  machine_type          = "e2-standard-2"
  min_node_count        = 1
  max_node_count        = 6
  deletion_protection   = var.gke_deletion_protection
  enable_network_policy = true

  # Scales to zero unless the code runner is pointed at it.
  code_runner_pool = {
    total_min_nodes = 0
    total_max_nodes = 1
  }

  # dev now uses a public endpoint locked to the WireGuard server's external IP (same pattern as stg).
  enable_private_endpoint = false
  extra_authorized_cidrs  = ["${data.terraform_remote_state.wireguard.outputs.wireguard_public_ip}/32"]

  depends_on = [module.dev]
}

module "connect_gateway_dev" {
  source = "../../modules/connect-gateway/gcp"

  project_id           = var.project_id
  environment          = "dev"
  cluster_id           = module.gke_dev.cluster_id
  github_wif_pool_name = data.terraform_remote_state.wireguard.outputs.github_wif_pool_name

  depends_on = [module.gke_dev]
}

module "deploy_ci_dev" {
  source = "../../modules/deploy-ci/gcp"

  project_id           = var.project_id
  environment          = "dev"
  membership_id        = module.connect_gateway_dev.membership_id
  github_wif_pool_name = data.terraform_remote_state.wireguard.outputs.github_wif_pool_name

  depends_on = [module.connect_gateway_dev]
}

module "eso_dev" {
  source = "../../modules/external-secrets/gcp"

  project_id  = var.project_id
  environment = "dev"

  depends_on = [module.gke_dev]
}

# Vertex AI identity owned by this project, so dev's Gemini traffic stops billing
# into playground-437609 via the shared gemini-vertex-sa key.
module "vertex_ai_dev" {
  source = "../../modules/vertex-ai/gcp"

  project_id  = var.project_id
  environment = "dev"
}

# Natural Language for toxicity scoring; replaces Perspective API (shuts down 2026-12-31).
module "text_moderation_dev" {
  source = "../../modules/text-moderation/gcp"

  project_id = var.project_id
}

module "external_dns_dev" {
  source = "../../modules/external-dns/gcp"

  project_id  = var.project_id
  environment = "dev"

  depends_on = [module.eso_dev]
}

module "arc_gha_dev" {
  source = "../../modules/arc-gha/gcp"

  project_id  = var.project_id
  environment = "dev"

  depends_on = [module.eso_dev]
}

# GitHub App for the rhesis-gitops runners. The values are added by hand.
module "arc_gha_gitops_dev" {
  source = "../../modules/arc-gha/gcp"

  project_id                  = var.project_id
  environment                 = "dev"
  name                        = "gitops-arc"
  manage_placeholder_versions = false

  depends_on = [module.eso_dev]
}

module "internal_dns_dev" {
  source = "../../modules/internal-dns/gcp"

  project_id        = var.project_id
  environment       = "dev"
  tsig_key_rotation = "2026-11-12"

  depends_on = [module.eso_dev]
}

module "ingress_dev" {
  source = "../../modules/ingress/gcp"

  project_id           = var.project_id
  environment          = "dev"
  region               = var.region
  ilb_subnet_self_link = module.dev.subnet_self_links["ilb"]
  internal_lb_ip       = local.cidrs.dev.ingress_internal_ip

  depends_on = [module.dev]
}

# ── GCS: file storage (no CNPG backup bucket in dev — Bitnami PostgreSQL) ─
# Previously delegated to the root main.tf, but the root uses a single provider/project
# which conflicts with the multi-project layout. Managed here instead.

module "gcs_dev" {
  source = "../../modules/storage-buckets/gcp"

  project_id  = var.project_id
  environment = "dev"
  location    = var.region

  file_storage_bucket_name = var.file_storage_bucket_name
  cnpg_backup_bucket_name  = null
  force_destroy            = var.force_destroy
  file_storage_iam_members = []
  cnpg_backup_iam_members  = []
}

# ArgoCD bootstrap is done locally via VPN after GKE is up.

# Allow DNS (port 53) from GKE nodes/pods to the WireGuard server's BIND9 resolver.
# Managed here (not in the wireguard module) because TF_SA_WIREGUARD lacks firewall
# permissions in this project — TF_SA_DEV already has them.
resource "google_compute_firewall" "wireguard_dns" {
  name     = "wireguard-allow-dns-dev"
  network  = module.dev.vpc_name
  project  = var.project_id
  priority = 900

  allow {
    protocol = "tcp"
    ports    = ["53"]
  }
  allow {
    protocol = "udp"
    ports    = ["53"]
  }
  allow {
    protocol = "icmp"
  }

  source_ranges = [local.cidrs.dev.nodes, local.cidrs.dev.pods]
  target_tags   = ["wireguard-server"]

  depends_on = [module.dev]
}

# ── Return-side peering: dev VPC → wireguard VPC (cross-project) ────
# Required for BIND9/DNS routing from GKE pods and for kubectl via WireGuard VPN.
# Both sides must exist for ACTIVE state.
# wireguard VPC self-link is deterministic: vpc-wireguard in rhesis-platform-admin.
resource "google_compute_network_peering" "dev_to_wireguard" {
  name         = "peering-dev-to-wireguard"
  network      = module.dev.vpc_self_link
  peer_network = "https://www.googleapis.com/compute/v1/projects/rhesis-platform-admin/global/networks/vpc-wireguard"

  import_subnet_routes_with_public_ip = true
  export_subnet_routes_with_public_ip = true

  # Pinned to the provider default rather than omitted, so this peering's custom-route
  # setting is explicit in code. prd deliberately differs (true) -- see the longer note on
  # google_compute_network_peering.prd_to_wireguard in envs/prd/main.tf. DNS and VPN access
  # to dev work with this off, which is the evidence that prd's true is inert.
  export_custom_routes = false

  timeouts { create = "15m" }

  depends_on = [module.dev]
}

# Generate cluster.env for ingress-nginx-internal (single source of truth)
resource "local_file" "cluster_env_dev" {
  content              = <<-EOT
# Generated by Terraform from terraform/infrastructure/envs/dev. Do not edit by hand.
region=${var.region}
ilb-subnet-name=${module.dev.ilb_subnet_name}
internal-lb-ip=${local.cidrs.dev.ingress_internal_ip}
EOT
  filename             = "${path.module}/../../../../kubernetes/clusters/dev/ingress-nginx-internal/cluster.env"
  file_permission      = "0644"
  directory_permission = "0755"
}

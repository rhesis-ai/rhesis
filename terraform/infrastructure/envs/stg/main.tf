# Standalone stg network (no peering). For full deploy with peerings run from infrastructure/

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
    prefix = "terraform/infrastructure/envs/stg"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Read WireGuard server's reserved external IP from its Terraform state.
# Avoids hardcoding the IP in cidrs.tf — if the VM is ever recreated the
# google_compute_address resource retains the same address, and this reference
# automatically picks up any change after a wireguard apply.
data "terraform_remote_state" "wireguard" {
  backend = "gcs"
  config = {
    bucket = var.state_bucket
    prefix = "terraform/infrastructure/envs/wireguard"
  }
}

module "stg" {
  source = "../../modules/network/gcp"

  project_id         = var.project_id
  environment        = "stg"
  region             = var.region
  network_cidr       = local.cidrs.stg.network
  create_gke_subnets = true
  node_cidr          = local.cidrs.stg.nodes
  ilb_cidr           = local.cidrs.stg.ilb
  master_cidr        = local.cidrs.stg.master
  pod_cidr           = local.cidrs.stg.pods
  service_cidr       = local.cidrs.stg.services
}

module "gke_stg" {
  source = "../../modules/kubernetes/gcp"

  project_id             = var.project_id
  environment            = "stg"
  region                 = var.region
  vpc_name               = module.stg.vpc_name
  nodes_subnet_self_link = module.stg.subnet_self_links["nodes"]
  master_cidr            = local.cidrs.stg.master
  node_cidr              = local.cidrs.stg.nodes
  pod_cidr               = local.cidrs.stg.pods
  service_cidr           = local.cidrs.stg.services
  wireguard_cidr         = local.cidrs.wireguard.network
  machine_type           = "e2-standard-2"
  min_node_count         = 1
  max_node_count         = 3
  deletion_protection    = var.gke_deletion_protection
  enable_network_policy  = true

  code_runner_pool = {
    total_min_nodes = 0
    total_max_nodes = 1
  }

  # stg/prd use public endpoint locked to WireGuard VPN CIDR (master_authorized_networks).
  # dev keeps private endpoint via Shared VPC cross-project NIC (already running, immutable field).
  # WireGuard external IP is read from wireguard env remote state (google_compute_address.wireguard)
  # so it tracks automatically if the reserved address ever changes after a wireguard apply.
  enable_private_endpoint = false
  extra_authorized_cidrs  = ["${data.terraform_remote_state.wireguard.outputs.wireguard_public_ip}/32"]

  depends_on = [module.stg]
}

module "connect_gateway_stg" {
  source = "../../modules/connect-gateway/gcp"

  project_id           = var.project_id
  environment          = "stg"
  cluster_id           = module.gke_stg.cluster_id
  github_wif_pool_name = data.terraform_remote_state.wireguard.outputs.github_wif_pool_name

  depends_on = [module.gke_stg]
}

module "deploy_ci_stg" {
  source = "../../modules/deploy-ci/gcp"

  project_id           = var.project_id
  environment          = "stg"
  membership_id        = module.connect_gateway_stg.membership_id
  github_wif_pool_name = data.terraform_remote_state.wireguard.outputs.github_wif_pool_name

  depends_on = [module.connect_gateway_stg]
}

# The release copies the images stg tested into prd's registry instead of
# rebuilding them (publish-release.yml, promote-images). deploy-ci-prd reads
# them here; it writes them on the prd side (modules/deploy-ci).
data "terraform_remote_state" "prd" {
  backend = "gcs"
  config = {
    bucket = var.state_bucket
    prefix = "terraform/infrastructure/envs/prd"
  }
}

resource "google_artifact_registry_repository_iam_member" "prd_release_reads_images" {
  project    = var.project_id
  location   = "europe-west4"
  repository = "rhesis"
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${data.terraform_remote_state.prd.outputs.deploy_ci_service_account_email}"
}

module "eso_stg" {
  source = "../../modules/external-secrets/gcp"

  project_id  = var.project_id
  environment = "stg"

  depends_on = [module.gke_stg]
}

# Vertex AI identity owned by this project, so stg's Gemini traffic stops billing
# into playground-437609 via the shared gemini-vertex-sa key.
module "vertex_ai_stg" {
  source = "../../modules/vertex-ai/gcp"

  project_id  = var.project_id
  environment = "stg"
}

# Natural Language for toxicity scoring; replaces Perspective API (shuts down 2026-12-31).
module "text_moderation_stg" {
  source = "../../modules/text-moderation/gcp"

  project_id = var.project_id
}

module "external_dns_stg" {
  source = "../../modules/external-dns/gcp"

  project_id  = var.project_id
  environment = "stg"

  depends_on = [module.eso_stg]
}

module "arc_gha_stg" {
  source = "../../modules/arc-gha/gcp"

  project_id  = var.project_id
  environment = "stg"

  depends_on = [module.eso_stg]
}

# GitHub App for the rhesis-gitops runners. The values are added by hand.
module "arc_gha_gitops_stg" {
  source = "../../modules/arc-gha/gcp"

  project_id                  = var.project_id
  environment                 = "stg"
  name                        = "gitops-arc"
  manage_placeholder_versions = false

  depends_on = [module.eso_stg]
}

module "internal_dns_stg" {
  source = "../../modules/internal-dns/gcp"

  project_id        = var.project_id
  environment       = "stg"
  tsig_key_rotation = "2026-11-12"

  depends_on = [module.eso_stg]
}

module "ingress_stg" {
  source = "../../modules/ingress/gcp"

  project_id           = var.project_id
  environment          = "stg"
  region               = var.region
  ilb_subnet_self_link = module.stg.subnet_self_links["ilb"]
  internal_lb_ip       = local.cidrs.stg.ingress_internal_ip

  depends_on = [module.stg]
}

# ── GCS: file storage + CNPG backups ────────────────────────────────
# Previously delegated to the root main.tf, but the root uses a single provider/project
# which conflicts with the multi-project layout. Managed here instead.

module "gcs_stg" {
  source = "../../modules/storage-buckets/gcp"

  project_id  = var.project_id
  environment = "stg"
  location    = var.region

  file_storage_bucket_name = var.file_storage_bucket_name
  cnpg_backup_bucket_name  = var.cnpg_backup_bucket_name
  force_destroy            = var.force_destroy
  file_storage_iam_members = []
  cnpg_backup_iam_members  = []
}

# CloudNativePG Barman: GSA + Workload Identity binding for WAL/base backups.
# Secret IDs must match kubernetes/clusters/stg/rhesis/cnpg-gcs-externalsecret.yaml
module "cnpg_barman_stg" {
  source = "../../modules/cnpg-barman-sa-gcp"

  project_id                 = var.project_id
  environment                = "stg"
  backup_bucket_name         = var.cnpg_backup_bucket_name
  kubernetes_service_account = "rhesis-stg"

  depends_on = [module.gcs_stg, module.gke_stg]
}

# ArgoCD bootstrap is done locally via VPN after GKE is up (requires private endpoint access).

# Allow DNS (port 53) from GKE nodes/pods to the WireGuard server's BIND9 resolver.
# Managed here (not in the wireguard module) because TF_SA_WIREGUARD lacks firewall
# permissions in this project — TF_SA_STG already has them.
resource "google_compute_firewall" "wireguard_dns" {
  name     = "wireguard-allow-dns-stg"
  network  = module.stg.vpc_name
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

  source_ranges = [local.cidrs.stg.nodes, local.cidrs.stg.pods]
  target_tags   = ["wireguard-server"]

  depends_on = [module.stg]
}

# ── Return-side peering: stg VPC → wireguard VPC (cross-project) ────
# Required for BIND9/DNS routing from GKE pods and for kubectl via WireGuard VPN.
# Both sides must exist for ACTIVE state.
resource "google_compute_network_peering" "stg_to_wireguard" {
  name         = "peering-stg-to-wireguard"
  network      = module.stg.vpc_self_link
  peer_network = "https://www.googleapis.com/compute/v1/projects/rhesis-platform-admin/global/networks/vpc-wireguard"

  import_subnet_routes_with_public_ip = true
  export_subnet_routes_with_public_ip = true

  # Pinned to the provider default rather than omitted, so this peering's custom-route
  # setting is explicit in code. prd deliberately differs (true) -- see the longer note on
  # google_compute_network_peering.prd_to_wireguard in envs/prd/main.tf. DNS and VPN access
  # to stg work with this off, which is the evidence that prd's true is inert.
  export_custom_routes = false

  timeouts { create = "15m" }

  depends_on = [module.stg]
}

# Generate cluster.env for ingress-nginx-internal (single source of truth)
resource "local_file" "cluster_env_stg" {
  content              = <<-EOT
# Generated by Terraform from terraform/infrastructure/envs/stg. Do not edit by hand.
region=${var.region}
ilb-subnet-name=${module.stg.ilb_subnet_name}
internal-lb-ip=${local.cidrs.stg.ingress_internal_ip}
EOT
  filename             = "${path.module}/../../../../kubernetes/clusters/stg/ingress-nginx-internal/cluster.env"
  file_permission      = "0644"
  directory_permission = "0755"
}

variable "project_id" {
  description = "GCP project ID"
  type        = string
}

variable "environment" {
  description = "Environment name (wireguard)"
  type        = string
  default     = "wireguard"
}

variable "region" {
  description = "GCP region"
  type        = string
}

variable "vpc_name" {
  description = "VPC network name"
  type        = string
}

variable "subnet_self_link" {
  description = "Subnet self link"
  type        = string
}

variable "wireguard_tunnel_ip" {
  description = "WireGuard tunnel interface IP (wg0 address, used by VPN clients)"
  type        = string
  default     = "10.0.0.1"
  validation {
    condition     = can(regex("^\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}$", var.wireguard_tunnel_ip))
    error_message = "Must be a valid IPv4 address (e.g., 10.0.0.1)."
  }
}

variable "wireguard_subnet_ip" {
  description = "WireGuard VM IP in the GCP VPC subnet (primary NIC address)"
  type        = string
  default     = "10.0.0.10"
  validation {
    condition     = can(regex("^\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}$", var.wireguard_subnet_ip))
    error_message = "Must be a valid IPv4 address (e.g., 10.0.0.10)."
  }
}

variable "wireguard_port" {
  description = "WireGuard listen port"
  type        = number
  default     = 51820
}

variable "wireguard_peer_cidr" {
  description = "WireGuard peer CIDR range"
  type        = string
  default     = "10.0.0.0/24"
  validation {
    condition     = can(cidrhost(var.wireguard_peer_cidr, 0))
    error_message = "Must be a valid CIDR block (e.g., 10.0.0.0/24)."
  }
}

variable "wireguard_peers" {
  description = "List of WireGuard peers with subnet access. Each peer generates its own key pair (wg genkey | wg pubkey) and supplies only the public key."
  type = list(object({
    identifier = string
    ip         = string
    subnets    = list(string)
    public_key = string
  }))

  validation {
    condition     = alltrue([for p in var.wireguard_peers : can(regex("^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw480]=$", p.public_key))])
    error_message = "Each peer public_key must be a WireGuard public key (wg pubkey output)."
  }
}

variable "server_public_key" {
  description = "The server's public key, printed by the apply that generates it on the VM. Only used to render peer_configs."
  type        = string
  default     = null
}

variable "server_key_rotation" {
  description = "Changing this makes the VM generate a new server private key on the next apply."
  type        = string
  default     = "initial"

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]+$", var.server_key_rotation))
    error_message = "server_key_rotation may only contain letters, digits, '.', '_' and '-'."
  }
}

variable "subnet_cidrs" {
  description = "Map of environment names to network CIDR blocks"
  type        = map(string)
  validation {
    condition     = alltrue([for cidr in values(var.subnet_cidrs) : can(cidrhost(cidr, 0))])
    error_message = "All values must be valid CIDR blocks."
  }
}

variable "master_cidrs" {
  description = "Map of environment to GKE master CIDR blocks"
  type        = map(string)
  validation {
    condition     = alltrue([for cidr in values(var.master_cidrs) : can(cidrhost(cidr, 0))])
    error_message = "All values must be valid CIDR blocks."
  }
}

variable "machine_type" {
  description = "VM machine type"
  type        = string
  default     = "e2-micro"
}

variable "disk_size_gb" {
  description = "Boot disk size in GB"
  type        = number
  default     = 10
}

variable "deletion_protection" {
  description = "Enable deletion protection for WireGuard server"
  type        = bool
  default     = true
}

variable "env_nics" {
  description = "Extra NICs in env VPCs for forwarding kubectl traffic to GKE master (eth1 onwards, in list order)"
  type = list(object({
    subnet_self_link = string
    network_ip       = string
    master_cidr      = string
    environment      = string
    pod_cidr         = string
    service_cidr     = string
    node_cidr        = string
    vpc_name         = string
  }))
  default = []
}

variable "gke_public_endpoints" {
  description = "Map of env name to GKE cluster public endpoint IP, for kubectl access through the VPN"
  type        = map(string)
  default     = {}
}

variable "bind9_tsig_keys" {
  description = "TSIG keys for BIND9 dynamic update (env → {keyname, secret})"
  type = map(object({
    keyname = string
    secret  = string
  }))
  default = {}
}

variable "bind9_allowed_names" {
  description = "Per-environment list of DNS hostnames each TSIG key may update. Keys must match bind9_tsig_keys env names. Each entry generates a subdomain grant covering the hostname and its sub-names (TXT ownership, ACME challenge records)."
  type        = map(list(string))
  default     = {}

  validation {
    condition     = alltrue([for name in flatten(values(var.bind9_allowed_names)) : endswith(name, ".${var.bind9_domain}")])
    error_message = "bind9_allowed_names must be hostnames under bind9_domain."
  }
}

variable "bind9_domain" {
  description = "Domain BIND9 serves to VPN clients and cluster pods, e.g. example.com. Required with bind9_tsig_keys."
  type        = string
  default     = ""

  validation {
    condition     = var.bind9_domain != "" || length(var.bind9_tsig_keys) == 0
    error_message = "Set bind9_domain when bind9_tsig_keys is set."
  }

  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+)?$", var.bind9_domain))
    error_message = "bind9_domain must be a lowercase domain without a trailing dot."
  }
}

variable "bind9_public_names" {
  description = "Hostnames under bind9_domain that BIND9 must not answer from its own zone. Each gets a static-stub zone pointing at bind9_public_name_servers, so VPN clients and cluster pods get the public answer instead of an internal record."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for name in var.bind9_public_names : endswith(lower(trimsuffix(name, ".")), ".${var.bind9_domain}")
    ])
    error_message = "bind9_public_names must be hostnames under bind9_domain."
  }

  validation {
    condition     = length(var.bind9_public_names) == 0 || length(var.bind9_public_name_servers) > 0
    error_message = "Set bind9_public_name_servers when bind9_public_names is set."
  }
}

variable "bind9_public_name_servers" {
  description = "Public name servers of bind9_domain (dig NS example.com), used for bind9_public_names."
  type        = list(string)
  default     = []
}

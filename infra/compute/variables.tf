variable "project_id" {
  type = string
}
variable "region" {
  type    = string
  default = "eu01"
}
variable "availability_zone" {
  type = string
}
variable "image_id" {
  type = string
}
variable "machine_type" {
  type    = string
  default = "n2.28d.g2"
  validation {
    condition     = var.machine_type == "n2.28d.g2"
    error_message = "This test is intentionally restricted to n2.28d.g2."
  }
}
variable "ssh_public_key_path" {
  type    = string
  default = "../../.local/id_ed25519.pub"
}
variable "ssh_allowed_cidr" {
  description = "Operator's public IPv4 address with /32. API is only accessible through SSH."
  type        = string
  validation {
    condition     = can(cidrhost(var.ssh_allowed_cidr, 0)) && endswith(var.ssh_allowed_cidr, "/32")
    error_message = "Use a single IPv4 address with /32 for SSH."
  }
}
variable "ssh_additional_allowed_cidrs" {
  description = "Additional client IPv4 /32 addresses allowed to reach the application's SSH jump host."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for cidr in var.ssh_additional_allowed_cidrs : can(cidrnetmask(cidr)) && endswith(cidr, "/32")])
    error_message = "Additional SSH access must be limited to individual IPv4 /32 addresses."
  }
}
variable "boot_volume_size_gb" {
  type    = number
  default = 256
}
variable "llama_commit" {
  description = "Pinned Bienenelfe 1.1 implementation from ggml-org/llama.cpp PR 32891."
  type        = string
  default     = "5f4d222898ddb12cf581edf1b7e841d80e0b2e17"
  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.llama_commit))
    error_message = "A full Git commit SHA is required."
  }
}
variable "web_allowed_cidrs" {
  description = "Client IPv4 /32 addresses allowed to access the Compose WebUI and API on TCP 8000."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for cidr in var.web_allowed_cidrs : can(cidrnetmask(cidr)) && endswith(cidr, "/32")])
    error_message = "WebUI access must be limited to individual IPv4 /32 addresses."
  }
}
variable "web_domain" {
  description = "HTTPS hostname for the authenticated public gateway. No password is stored in IaC."
  type        = string
  default     = ""
  validation {
    condition     = var.web_domain == "" || can(regex("^[A-Za-z0-9][A-Za-z0-9.-]+[A-Za-z0-9]$", var.web_domain))
    error_message = "Use a DNS hostname without scheme, port or path."
  }
}

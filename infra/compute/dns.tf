# Reuse an existing zone; only the private media host record is managed here.
variable "media_dns_zone_id" {
  description = "Existing STACKIT DNS zone ID. Empty disables the optional media record."
  type        = string
  default     = ""
}

variable "media_dns_label" {
  description = "Host label within the existing zone. The record resolves to the private NIC."
  type        = string
  default     = "kolibri-media"
  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", var.media_dns_label))
    error_message = "Use a single lowercase DNS host label, up to 63 characters."
  }
}

resource "stackit_dns_record_set" "media" {
  count      = var.media_enabled && var.media_dns_zone_id != "" ? 1 : 0
  project_id = var.project_id
  zone_id    = var.media_dns_zone_id
  name       = var.media_dns_label
  type       = "A"
  ttl        = 300
  records    = [stackit_network_interface.media[0].ipv4]
  comment    = "Private media worker; access through the application network or SSH jump host"
}

output "media_dns_name" {
  value = length(stackit_dns_record_set.media_canonical) > 0 ? stackit_dns_record_set.media_canonical[0].fqdn : (length(stackit_dns_record_set.media) > 0 ? stackit_dns_record_set.media[0].fqdn : null)
}

variable "web_dns_zone_id" {
  description = "Existing DNS zone for the canonical public application record. Empty disables management."
  type        = string
  default     = ""
}
variable "web_dns_label" {
  type    = string
  default = "bienenelfe"
}
resource "stackit_dns_record_set" "web" {
  count      = var.web_dns_zone_id != "" ? 1 : 0
  project_id = var.project_id
  zone_id    = var.web_dns_zone_id
  name       = var.web_dns_label
  type       = "A"
  ttl        = 300
  records    = [stackit_public_ip.kolibri.ip]
  comment    = "Canonical Bienenelfe application endpoint"
}
# Retain the existing media record for SSH configurations already in use.
resource "stackit_dns_record_set" "media_canonical" {
  count      = var.media_enabled && var.media_dns_zone_id != "" ? 1 : 0
  project_id = var.project_id
  zone_id    = var.media_dns_zone_id
  name       = "bienenelfe-media"
  type       = "A"
  ttl        = 300
  records    = [stackit_network_interface.media[0].ipv4]
  comment    = "Bienenelfe private media worker; SSH through the application host"
}

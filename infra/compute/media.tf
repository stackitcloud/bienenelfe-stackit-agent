# Optional dedicated media worker. It shares the private application network;
# SSH and the job API accept traffic only from the application server.
variable "media_enabled" {
  type    = bool
  default = false
}
variable "media_availability_zone" {
  type    = string
  default = ""
}
variable "media_volume_size_gb" {
  type    = number
  default = 512
}
variable "media_volume_performance_class" {
  description = "Model weights need higher throughput than the default 50 MB/s boot disk."
  type        = string
  default     = "storage_premium_perf6"
}

resource "stackit_security_group" "media" {
  count      = var.media_enabled ? 1 : 0
  project_id = var.project_id
  name       = "bienenelfe-media"
  stateful   = true
  labels     = merge(local.labels, { purpose = "media-inference" })
}
resource "stackit_security_group_rule" "media" {
  for_each          = var.media_enabled ? toset(["22", "8093"]) : toset([])
  project_id        = var.project_id
  security_group_id = stackit_security_group.media[0].security_group_id
  direction         = "ingress"
  ether_type        = "IPv4"
  ip_range          = "${stackit_network_interface.kolibri.ipv4}/32"
  protocol          = { name = "tcp" }
  port_range        = { min = tonumber(each.key), max = tonumber(each.key) }
}
resource "stackit_network_interface" "media" {
  count              = var.media_enabled ? 1 : 0
  project_id         = var.project_id
  network_id         = stackit_network.kolibri.network_id
  security_group_ids = [stackit_security_group.media[0].security_group_id]
  security           = true
  name               = "bienenelfe-media"
  labels             = merge(local.labels, { purpose = "media-inference" })
}
resource "stackit_server" "media" {
  count              = var.media_enabled ? 1 : 0
  project_id         = var.project_id
  name               = "bienenelfe-media"
  machine_type       = "n2.14d.g1"
  availability_zone  = var.media_availability_zone != "" ? var.media_availability_zone : var.availability_zone
  keypair_name       = stackit_key_pair.kolibri.name
  network_interfaces = [stackit_network_interface.media[0].network_interface_id]
  boot_volume = {
    source_type           = "image"
    source_id             = var.image_id
    size                  = var.media_volume_size_gb
    performance_class     = var.media_volume_performance_class
    delete_on_termination = true
  }
  agent = { provisioning_policy = "NEVER" }
  user_data = join("\n", ["#cloud-config", yamlencode({
    write_files = [{ path = "/opt/kolibri/install-media-host.sh", permissions = "0750", owner = "root:root", content = file("${path.module}/../../scripts/install-media-host.sh") }]
    runcmd      = [["bash", "/opt/kolibri/install-media-host.sh"]]
  })])
  labels     = merge(local.labels, { purpose = "media-inference" })
  depends_on = [stackit_security_group_rule.media]
  lifecycle {
    # cloud-init is first-boot provisioning; routine updates use deployment scripts.
    ignore_changes = [boot_volume.performance_class, user_data]
  }
}
output "media_private_ip" {
  value = var.media_enabled ? stackit_network_interface.media[0].ipv4 : null
}
output "media_server_id" {
  value = var.media_enabled ? stackit_server.media[0].server_id : null
}

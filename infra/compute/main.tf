locals {
  labels = { application = "bienenelfe", purpose = "gpu-test", managed-by = "opentofu" }
  cloud_init = join("\n", ["#cloud-config", yamlencode({
    write_files = [
      { path = "/opt/kolibri/install.sh", permissions = "0750", owner = "root:root", content = file("${path.module}/../../scripts/install.sh") },
      { path = "/opt/kolibri/llama.commit", permissions = "0644", owner = "root:root", content = var.llama_commit }
    ]
    runcmd = [["bash", "/opt/kolibri/install.sh"]]
  })])
}

resource "stackit_key_pair" "kolibri" {
  name       = "kolibri-test"
  public_key = trimspace(file(var.ssh_public_key_path))
}
resource "stackit_network" "kolibri" {
  project_id  = var.project_id
  name        = "bienenelfe"
  ipv4_prefix = "10.77.0.0/24"
  routed      = true
  labels      = local.labels
}
# STACKIT creates default outbound rules with each security group.
# Recreating the same rule explicitly results in a 409 Conflict.
resource "stackit_security_group" "kolibri" {
  project_id = var.project_id
  name       = "bienenelfe"
  stateful   = true
  labels     = local.labels
}
resource "stackit_security_group_rule" "ssh" {
  project_id        = var.project_id
  security_group_id = stackit_security_group.kolibri.security_group_id
  direction         = "ingress"
  ether_type        = "IPv4"
  ip_range          = var.ssh_allowed_cidr
  protocol          = { name = "tcp" }
  port_range        = { min = 22, max = 22 }
}
resource "stackit_security_group_rule" "ssh_additional" {
  for_each          = setsubtract(var.ssh_additional_allowed_cidrs, toset([var.ssh_allowed_cidr]))
  project_id        = var.project_id
  security_group_id = stackit_security_group.kolibri.security_group_id
  direction         = "ingress"
  ether_type        = "IPv4"
  ip_range          = each.value
  protocol          = { name = "tcp" }
  port_range        = { min = 22, max = 22 }
  description       = "Additional SSH client access to the application jump host"
}
resource "stackit_network_interface" "kolibri" {
  project_id         = var.project_id
  network_id         = stackit_network.kolibri.network_id
  security_group_ids = [stackit_security_group.kolibri.security_group_id]
  security           = true
  name               = "bienenelfe"
  labels             = local.labels
}
resource "stackit_public_ip" "kolibri" {
  project_id           = var.project_id
  network_interface_id = stackit_network_interface.kolibri.network_interface_id
  labels               = local.labels
}
resource "stackit_server" "kolibri" {
  project_id         = var.project_id
  name               = "bienenelfe"
  machine_type       = var.machine_type
  availability_zone  = var.availability_zone
  keypair_name       = stackit_key_pair.kolibri.name
  network_interfaces = [stackit_network_interface.kolibri.network_interface_id]
  boot_volume = {
    source_type           = "image"
    source_id             = var.image_id
    size                  = var.boot_volume_size_gb
    performance_class     = var.boot_volume_performance_class
    delete_on_termination = true
  }
  agent      = { provisioning_policy = "NEVER" }
  user_data  = local.cloud_init
  labels     = local.labels
  depends_on = [stackit_public_ip.kolibri, stackit_security_group_rule.ssh]
  lifecycle {
    # Managed in place by terraform_data.storage_performance; see storage.tf.
    # cloud-init is first-boot provisioning; routine updates use deployment scripts.
    ignore_changes = [boot_volume.performance_class, user_data]
  }
}

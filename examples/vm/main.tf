terraform {
  required_version = ">= 1.8.0"
  required_providers {
    stackit = {
      source  = "stackitcloud/stackit"
      version = "0.123.0"
    }
  }
}
provider "stackit" {
  default_region        = "eu01"
  enable_beta_resources = true
}
variable "project_id" { type = string }
variable "cpu" {
  type    = number
  default = 4
}
variable "ram" {
  description = "RAM in GiB; the machine-type API uses MB."
  type        = number
  default     = 16
}
variable "disksize" {
  description = "Boot volume size in GB."
  type        = number
  default     = 64
}
variable "disk_performance" {
  description = "Available STACKIT volume performance class, not a free IOPS value."
  type        = string
  default     = "premium_perf2"
}
variable "os" {
  description = "Exact available image name, e.g. Ubuntu 24.04."
  type        = string
  default     = "Ubuntu 24.04"
}
data "stackit_machine_types" "matching" {
  project_id = var.project_id
  filter = {
    vcpu = var.cpu
    ram  = var.ram * 1024
  }
}
data "stackit_images" "available" { project_id = var.project_id }
locals {
  matching_images = [
    for image in data.stackit_images.available.results : image
    if image.name == var.os && image.status == "AVAILABLE"
    && image.min_ram <= var.ram * 1024 && image.min_disk_size <= var.disksize
    && try(image.config.operating_system != "", true)
  ]
  machine_names = sort([for machine in data.stackit_machine_types.matching.results : machine.name])
  # For an actual deployment, also confirm that selected image and flavor use
  # compatible CPU architectures and the chosen AZ has allocatable capacity.
  machine_type = try(local.machine_names[0], null)
  image_id     = try(local.matching_images[0].image_id, null)
}
resource "stackit_network" "vm" {
  project_id  = var.project_id
  name        = "example-network"
  ipv4_prefix = "10.90.0.0/24"
  routed      = true
}
resource "stackit_network_interface" "vm" {
  project_id = var.project_id
  network_id = stackit_network.vm.network_id
}
resource "stackit_server" "vm" {
  project_id         = var.project_id
  name               = "example-vm"
  availability_zone  = "eu01-1"
  machine_type       = local.machine_type
  network_interfaces = [stackit_network_interface.vm.network_interface_id]
  boot_volume = {
    source_type           = "image"
    source_id             = local.image_id
    size                  = var.disksize
    performance_class     = var.disk_performance
    delete_on_termination = true
  }
  lifecycle {
    precondition {
      condition     = length(local.machine_names) > 0
      error_message = "No machine type matches the requested CPU/RAM."
    }
    precondition {
      condition     = length(local.matching_images) > 0
      error_message = "No image matches the requested OS and minimum RAM/disk requirements."
    }
  }
}
output "server_id" { value = stackit_server.vm.server_id }
output "private_ipv4" { value = stackit_network_interface.vm.ipv4 }

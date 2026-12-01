terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    stackit = {
      source  = "stackitcloud/stackit"
      version = "= 0.123.0"
    }
  }
}
provider "stackit" { default_region = "eu01" }
variable "project_id" {
  type = string
}
resource "stackit_secretsmanager_instance" "kolibri" {
  project_id = var.project_id
  name       = "kolibri-stackit-agent"
  lifecycle { prevent_destroy = true }
}
resource "stackit_objectstorage_bucket" "state" {
  project_id = var.project_id
  name       = "kolibri-tfstate-${var.project_id}"
  lifecycle { prevent_destroy = true }
}
resource "stackit_objectstorage_credentials_group" "state" {
  project_id = var.project_id
  name       = "kolibri-opentofu-state"
  lifecycle { prevent_destroy = true }
}
output "secrets_manager_id" { value = stackit_secretsmanager_instance.kolibri.instance_id }
output "state_bucket" { value = stackit_objectstorage_bucket.state.name }
output "state_credentials_group_id" { value = stackit_objectstorage_credentials_group.state.credentials_group_id }

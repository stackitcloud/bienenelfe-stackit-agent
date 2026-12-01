variable "boot_volume_performance_class" {
  type    = string
  default = "storage_premium_perf6"
}

# The pinned server provider preserves the boot performance class from state and
# forces server replacement on edits. The documented IaaS alpha endpoint supports
# online retyping; track that operation explicitly rather than replacing a GPU VM.
resource "terraform_data" "storage_performance" {
  for_each = merge({
    kolibri = { volume_id = stackit_server.kolibri.boot_volume.id, performance_class = var.boot_volume_performance_class }
    }, var.media_enabled ? {
    media = { volume_id = stackit_server.media[0].boot_volume.id, performance_class = var.media_volume_performance_class }
  } : {})
  input            = each.value
  triggers_replace = [each.value.volume_id, each.value.performance_class]
  provisioner "local-exec" {
    working_dir = "${path.module}/../.."
    command     = "python3 scripts/retype-volume.py --project-id \"$VOLUME_PROJECT_ID\" --region \"$VOLUME_REGION\" --volume-id \"$VOLUME_ID\" --performance-class \"$VOLUME_CLASS\" --apply"
    environment = {
      VOLUME_PROJECT_ID = var.project_id
      VOLUME_REGION     = var.region
      VOLUME_ID         = each.value.volume_id
      VOLUME_CLASS      = each.value.performance_class
    }
  }
}

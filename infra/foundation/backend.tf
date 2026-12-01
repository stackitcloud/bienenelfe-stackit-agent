# Bucket is supplied from ignored .local/deployment.json on init.
# Active state in STACKIT S3. Credentials come from scripts/env.sh, never HCL.
# Single-operator deployment: distributed locking is explicitly disabled.
terraform {
  backend "s3" {
    key                         = "foundation/terraform.tfstate"
    region                      = "eu01"
    endpoints                   = { s3 = "https://object.storage.eu01.onstackit.cloud" }
    use_path_style              = true
    use_lockfile                = false
    encrypt                     = true
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
  }
}

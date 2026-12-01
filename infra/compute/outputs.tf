output "server_id" { value = stackit_server.kolibri.server_id }
output "public_ip" { value = stackit_public_ip.kolibri.ip }
output "availability_zone" { value = var.availability_zone }
output "ssh_tunnel" {
  value = "ssh -i .local/id_ed25519 -o UserKnownHostsFile=.local/known_hosts -L 8000:127.0.0.1:8000 ubuntu@${stackit_public_ip.kolibri.ip}"
}

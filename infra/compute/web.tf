resource "stackit_security_group_rule" "web" {
  for_each          = var.web_domain == "" ? var.web_allowed_cidrs : toset([])
  project_id        = var.project_id
  security_group_id = stackit_security_group.kolibri.security_group_id
  direction         = "ingress"
  ether_type        = "IPv4"
  ip_range          = each.value
  protocol          = { name = "tcp" }
  port_range        = { min = 8000, max = 8000 }
  description       = "Bienenelfe WebUI and API from allowed client IPv4"
}

output "web_url" {
  value = var.web_domain != "" ? "https://${var.web_domain}/" : (length(var.web_allowed_cidrs) > 0 ? "http://${stackit_public_ip.kolibri.ip}:8000/" : null)
}

resource "stackit_security_group_rule" "https_gateway" {
  for_each          = var.web_domain != "" ? toset(["80", "443"]) : toset([])
  project_id        = var.project_id
  security_group_id = stackit_security_group.kolibri.security_group_id
  direction         = "ingress"
  ether_type        = "IPv4"
  ip_range          = "0.0.0.0/0"
  protocol          = { name = "tcp" }
  port_range        = { min = tonumber(each.value), max = tonumber(each.value) }
  description       = "Authenticated HTTPS gateway or ACME HTTP challenge and HTTPS redirect"
}

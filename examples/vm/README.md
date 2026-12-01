STACKIT VM from an empty project – reference example

Variables: project_id, cpu, ram (GiB), disksize (GB), disk_performance
(STACKIT performance class), os (exact image name).

Checked: tofu init -backend=false and tofu validate with Provider 0.123.0.
No plan was executed against a project and no apply was executed.

The data sources stackit_machine_types and stackit_images require in this
provider version enable_beta_resources = true. The example selects a suitable
flavor based on CPU/RAM and an image based on name/minimal requirements.

Before a real apply: provide credentials via a provider-supported secure
method; set project_id; check AZ eu01-1 and Region eu01 as well as image/
CPU architecture, free capacity, quotas and the performance class.
A private VM with network and NIC is created. Public IP, SSH keys and
additional ingress rules are intentionally not a prerequisite of this example.

#!/usr/bin/env python3
"""Change a STACKIT volume performance class in place through IaaS v2alpha1.

No server operation, detach, filesystem change or volume replacement is issued.
The provider's boot_volume.performance_class currently forces replacement, so
OpenTofu calls this operation through terraform_data instead. Tokens stay in memory.
"""

import argparse
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid


def retype(request, project, region, volume, target, apply=False, timeout=900):
    prefix = f"/v2/projects/{project}/regions/{region}"
    path = prefix + "/volumes/" + volume
    current = request("GET", path)
    if current["status"] not in ("ATTACHED", "AVAILABLE"):
        raise RuntimeError("The volume has an operation in progress; wait before retrying")
    if current["performanceClass"] == target:
        return False
    # Validate the target before asking the service to change anything.
    request("GET", prefix + "/volume-performance-classes/" + target)
    if not apply:
        raise RuntimeError(
            f"Storage class differs: {current['performanceClass']} -> {target}. Use --apply to change it in place."
        )
    print(
        f"Changing attached volume performance: {current['performanceClass']} -> {target}",
        flush=True,
    )
    request(
        "POST",
        f"/v2alpha1/projects/{project}/regions/{region}/volumes/{volume}/retype",
        {"performanceClass": target},
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = request("GET", path)
        if current["performanceClass"] == target and current["status"] in ("ATTACHED", "AVAILABLE"):
            return True
        time.sleep(5)
    raise RuntimeError("Storage operation is still pending; inspect the volume before retrying")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=lambda value: str(uuid.UUID(value)), required=True)
    parser.add_argument("--volume-id", type=lambda value: str(uuid.UUID(value)), required=True)
    parser.add_argument("--region", default="eu01", choices=["eu01", "eu02"])
    parser.add_argument("--performance-class", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if (
        not args.performance_class.startswith("storage_premium_perf")
        or not args.performance_class.removeprefix("storage_premium_perf").isdigit()
    ):
        parser.error("Expected a STACKIT storage_premium_perf class")
    token = os.environ.get("STACKIT_ACCESS_TOKEN")
    if not token:
        token = subprocess.check_output(
            [
                "stackit",
                "auth",
                "activate-service-account",
                "--service-account-key-path",
                os.environ["STACKIT_SERVICE_ACCOUNT_KEY_PATH"],
                "--only-print-access-token",
            ],
            text=True,
        ).strip()

    def request(method, path, payload=None):
        req = urllib.request.Request(
            "https://iaas.api.stackit.cloud" + path,
            method=method,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            data=json.dumps(payload).encode() if payload is not None else None,
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            data = response.read()
            return json.loads(data) if data else None

    try:
        changed = retype(
            request,
            args.project_id,
            args.region,
            args.volume_id,
            args.performance_class,
            args.apply,
        )
        print(
            "Storage performance verified"
            + (" after in-place change." if changed else "; already configured.")
        )
    except urllib.error.HTTPError as error:
        raise SystemExit(
            f"Storage API returned HTTP {error.code}; no server replacement was attempted."
        )
    except RuntimeError as error:
        raise SystemExit(str(error))


if __name__ == "__main__":
    main()

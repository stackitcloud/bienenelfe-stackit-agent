"""Probe device access without reserving GPU memory in the API process."""

import subprocess

UNAVAILABLE = "The media GPU is unavailable. Please try again after the service recovers."


def gpu_available():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        return result.returncode == 0 and any(
            line.startswith("GPU-") for line in result.stdout.splitlines()
        )
    except (OSError, subprocess.TimeoutExpired):
        return False

"""Import the canonical image contract in Docker and local development."""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "contracts"))
from image_plan import (
    ImagePlan,
    assess_review,
    assess_observation,
    checks,
    compile_prompt,
    digest,
    envelope,
)

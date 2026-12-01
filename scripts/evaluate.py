#!/usr/bin/env python3
"""Run only curated evaluation tasks on the existing server; no production DB export."""

import argparse, io, shlex, subprocess, tarfile, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def ssh(command, data=None):
    return subprocess.run(
        [str(ROOT / "scripts/ssh.sh"), command],
        cwd=ROOT,
        input=data,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["retrieval", "end-to-end", "frozen", "compare"])
    p.add_argument("--backend", default=None)
    p.add_argument("--split", choices=["development", "holdout"], default="development")
    p.add_argument("--ids")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--scope", choices=["global", "topic"], default="global")
    args = p.parse_args()
    if args.limit is not None and not 1 <= args.limit <= 100:
        p.error("limit must be between 1 and 100")
    if args.mode != "compare" and args.scope != "global":
        p.error("scope is only supported for compare")
    runid = uuid.uuid4().hex
    target = "/tmp/kolibri-evaluation-" + runid
    source = ROOT / "evaluation"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name in (
            "run.py",
            "scenarios.py",
            "cases.yaml",
            "backends.example.yaml",
            "reference-snapshot.yaml",
            *(
                [
                    "evidence.py",
                    "compare-retrieval.py",
                    "evidence-cases.yaml",
                    "evidence-snapshot.yaml",
                ]
                if args.mode == "compare"
                else []
            ),
        ):
            path = source / name
            if path.is_symlink() or not path.resolve().is_relative_to(source.resolve()):
                raise ValueError("Evaluation files must be regular files")
            if path.exists():
                tar.add(path, arcname=name)
    ssh("sudo mkdir -p " + target + " && sudo tar -xzf - -C " + target, buffer.getvalue())
    ssh("sudo docker cp " + target + " kolibri-knowledge-1:" + target)
    command = [
        "sudo",
        "docker",
        "exec",
        "kolibri-knowledge-1",
        "python",
        target + "/run.py",
        "--mode",
        args.mode,
        "--backend",
        args.backend or ("kolibri" if args.mode == "frozen" else "assistant"),
        "--split",
        args.split,
        "--limit",
        str(args.limit or 6),
        "--output",
        target + "/results.jsonl",
    ]
    if args.mode == "compare":
        if args.split != "development" or args.ids or args.backend:
            p.error(
                "compare uses the reviewed development evidence set and fixed internal search endpoint"
            )
        command = [
            "sudo",
            "docker",
            "exec",
            "kolibri-knowledge-1",
            "python",
            target + "/compare-retrieval.py",
            "--scope",
            args.scope,
            "--limit",
            str(args.limit or 12),
            "--output",
            target + "/results.jsonl",
        ]
    if args.ids:
        command += ["--ids", args.ids]
    if args.mode == "frozen":
        command += ["--snapshot", target + "/reference-snapshot.yaml"]
    print(ssh(shlex.join(command)).decode(), end="")
    # Export only the explicitly requested evaluation artifact, not the DB.
    data = ssh("sudo docker exec kolibri-knowledge-1 cat " + target + "/results.jsonl")
    output = source / "results" / f"{args.mode}-{runid}.jsonl"
    output.parent.mkdir(exist_ok=True)
    with output.open("xb") as f:
        f.write(data)
    print("Saved:", output)
    # Temporary inputs contain only public test data; keep failed runs for diagnosis.
    ssh("sudo docker exec kolibri-knowledge-1 rm -rf " + target + " && sudo rm -rf " + target)


if __name__ == "__main__":
    main()

"""Publish an immutable transcript index without exposing partially uploaded shards."""
import argparse
import json
import subprocess
from pathlib import Path


def publish(root, revision, run, batch_bytes=256 * 1024**2):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    def commit(message):
        if not git("diff", "--cached", "--name-only"):
            return False
        git("commit", "--quiet", "-m", message)
        return True

    source = json.loads((root / "manifest.json").read_text())
    if source["revision"] != revision or not source["documents"]:
        raise ValueError("Generated manifest does not describe the requested revision")
    if git("diff", "--cached", "--name-only"):
        raise ValueError("The index worktree already has staged changes")

    # Keep the public ref and its immutable current.json on the previous complete
    # index until the final fast-forward. An interrupted push can only expose a
    # partial tree on this workflow run's staging ref.
    staging = f"refs/heads/staging/transcript-index-{run}"
    git("check-ref-format", staging)
    changed = git("ls-files", "-mo", "--exclude-standard", "-z", "--", "*.gz")
    batch = []
    size = 0
    uploaded = False

    def upload(paths):
        git("add", "-A", "--", *paths)
        if not commit(f"Stage transcript shards for {revision}"):
            return False
        git("push", "origin", f"HEAD:{staging}")
        return True

    try:
        for name in sorted(set(changed.decode().split("\0")) - {""}):
            path = root / name
            length = path.stat().st_size if path.exists() else 0
            if batch and size + length > batch_bytes:
                uploaded = upload(batch) or uploaded
                batch, size = [], 0
            batch.append(name)
            size += length
        if batch:
            uploaded = upload(batch) or uploaded
        git("add", "--", "manifest.json")
        if not commit(f"Index machine-data at {revision}") and not uploaded:
            return
        immutable = git("rev-parse", "HEAD").decode().strip()
        (root / "current.json").write_text(json.dumps({"commit": immutable}) + "\n")
        git("add", "--", "current.json")
        git("commit", "--quiet", "-m", "Activate verified transcript index")
        git("push", "origin", "HEAD:refs/heads/corpus-search-index")
    finally:
        if uploaded:
            git("push", "origin", f":{staging}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worktree", type=Path)
    parser.add_argument("revision")
    parser.add_argument("run")
    args = parser.parse_args()
    publish(args.worktree, args.revision, args.run)

"""Publish in small pushes and switch readers only after the complete index is available."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time


PUBLIC = "refs/heads/corpus-search-index"


def publish(root, revision, run, batch_bytes=256 * 1024**2):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    def remote_tip(ref):
        rows = git("ls-remote", "--refs", "origin", ref)
        return rows.split()[0] if rows else None

    def push(ref):
        target = git("rev-parse", "HEAD")
        for attempt in range(3):
            try:
                git("push", "origin", f"HEAD:{ref}")
            except subprocess.CalledProcessError:
                # A lost acknowledgement can follow a successful remote update.
                if remote_tip(ref) == target:
                    return
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
            else:
                return

    manifest = json.loads((root / "manifest.json").read_text())
    count = manifest["documents"]
    if manifest["revision"] != revision or min(count, manifest["chunk"], manifest["buckets"]) <= 0:
        raise ValueError("Generated manifest does not describe the requested revision")
    chunks = (count + manifest["chunk"] - 1) // manifest["chunk"]
    for kind, total in (("docs", chunks), ("terms", manifest["buckets"]), ("pairs", manifest["buckets"])):
        for number in range(total):
            path = root / f"{kind}-{number}.gz"
            if not path.is_file() or not path.stat().st_size:
                raise ValueError(f"Missing transcript shard: {path.name}")
    if git("diff", "--cached", "--name-only"):
        raise ValueError("The index worktree already has staged changes")

    staging = f"refs/heads/staging/transcript-index-{run}"
    git("check-ref-format", staging)
    if remote_tip(staging) or remote_tip(PUBLIC) != git("rev-parse", "HEAD"):
        raise ValueError("Staging ref already in use or public index advanced")

    def upload(paths, size):
        print(f"Staging {len(paths)} shards ({size:,} bytes)", flush=True)
        git("add", "-A", "--", *paths)
        if not git("diff", "--cached", "--name-only"):
            return
        git("commit", "--quiet", "-m", f"Stage transcript shards for {revision}")
        push(staging)

    # Each push advertises the preceding batch as already present on origin.
    # Only the final fast-forward changes current.json on the public branch.
    changed = git("ls-files", "-mo", "--exclude-standard", "-z", "--", "*.gz")
    batch = []
    size = 0
    base = git("rev-parse", "HEAD")
    try:
        for name in sorted(set(changed.split("\0")) - {""}):
            path = root / name
            length = path.stat().st_size if path.exists() else 0
            if length > batch_bytes:
                raise ValueError(f"Transcript shard exceeds upload budget: {name}")
            if batch and size + length > batch_bytes:
                upload(batch, size)
                batch, size = [], 0
            batch.append(name)
            size += length
        if batch:
            upload(batch, size)
        git("add", "--", "manifest.json")
        if git("diff", "--cached", "--name-only"):
            git("commit", "--quiet", "-m", f"Index machine-data at {revision}")
        elif git("rev-parse", "HEAD") == base:
            return
        immutable = git("rev-parse", "HEAD")
        (root / "current.json").write_text(json.dumps({"commit": immutable}) + "\n")
        git("add", "--", "current.json")
        git("commit", "--quiet", "-m", "Activate verified transcript index")
        push(PUBLIC)
        if remote_tip(PUBLIC) != git("rev-parse", "HEAD"):
            raise RuntimeError("Could not confirm the published transcript index")
        print(f"Activated index {immutable} for {count:,} documents at {revision}", flush=True)
    finally:
        if changed:
            try:
                if remote_tip(staging):
                    git("push", "origin", f":{staging}")
            except subprocess.CalledProcessError:
                print(f"::warning::Unable to clean up {staging}", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worktree", type=Path)
    parser.add_argument("revision")
    parser.add_argument("run")
    args = parser.parse_args()
    publish(args.worktree, args.revision, args.run)

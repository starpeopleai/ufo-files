"""Stage the tracked site and gzip generated shards referenced by its manifests."""

import argparse
import gzip
import json
import shutil
import subprocess
from pathlib import Path


def stage(root, destination):
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    paths = {Path(name.decode()) for name in tracked.split(b"\0") if name}
    manifests = {}
    compressed = set()

    def pack(parent, name):
        path = parent / name
        if path not in paths or path.suffix != ".json" or ".." in path.parts:
            raise ValueError(f"Invalid Pages shard {path}")
        compressed.add(path)
        return name + ".gz"

    def manifest(path):
        data = json.loads((root / path).read_bytes())
        manifests[path] = data
        return data

    for name, fields in (("catalog.json", ("sectionShards", "documentShards", "sourceFamilyShards")),
                         ("clock_times.json", ("parts",)), ("date_review.json", ("recordShards",))):
        path = Path("data", name)
        data = manifest(path)
        for field in fields:
            for shard in data.get(field, []):
                shard["path"] = pack(path.parent, shard["path"])

    for path in sorted(paths):
        if path.parent == Path("data/topic-mentions") and not path.stem.rsplit("-", 1)[-1].isdigit():
            data = manifest(path)
            data["parts"] = [pack(path.parent, name) for name in data["parts"]]

    # Start with an empty destination so removed records cannot leak into a later build.
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError(f"Pages staging directory must be empty: {destination}")
    size = 0
    for path in sorted(paths):
        if path.parts[0].startswith(".") and path.name != ".nojekyll":
            continue
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if path in compressed:
            target = target.with_suffix(".json.gz")
            with (root / path).open("rb") as source, target.open("wb") as output:
                with gzip.GzipFile(filename="", mode="wb", compresslevel=5, fileobj=output, mtime=0) as packed:
                    shutil.copyfileobj(source, packed)
        elif path in manifests:
            target.write_text(json.dumps(manifests[path], ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        else:
            shutil.copyfile(root / path, target)
        size += target.stat().st_size
    print(f"Pages site: {size:,} bytes, {len(compressed)} compressed JSON shards", flush=True)
    if size > 1_000_000_000:
        raise ValueError("Staged site exceeds GitHub Pages' 1 GB published-site limit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    stage(Path(__file__).resolve().parents[1], parser.parse_args().destination.resolve())

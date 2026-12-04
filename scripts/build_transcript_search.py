"""Build a static full-text document index from immutable machine-data Git blobs."""
from array import array
from tempfile import TemporaryDirectory
import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unicodedata
import zlib
from functools import lru_cache

CHUNK = 512
BUCKETS = 1024
WORDS = re.compile(r"[^\W_]+")
OCR = {"ufo-files-archive-ocr/v1", "ufo-files-archive-html/v1"}


def tokens(text):
    normalized = unicodedata.normalize("NFKD", text.lower())
    return WORDS.findall("".join(c for c in normalized if not unicodedata.category(c).startswith("M")) if not normalized.isascii() else normalized)


@lru_cache(maxsize=16384)
def delta(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def shard(out, name, obj):
    path = out / name
    path.write_bytes(gzip.compress(encode(obj), compresslevel=4, mtime=0))


def build(root, revision, out):
    commit = subprocess.check_output(["git", "-C", root, "rev-parse", "--verify", revision + "^{commit}"], text=True).strip()
    tree = subprocess.check_output(["git", "-C", root, "ls-tree", "-rz", commit])
    files = {}
    for line in tree.split(b"\0"):
        if not line:
            continue
        header, raw_path = line.split(b"\t", 1)
        mode, _, oid = header.split()
        path = raw_path.decode()
        if mode in (b"100644", b"100755") and "/" in path and not path.startswith((".", "tests/", "scripts/")):
            files[path] = oid
    index, last = {}, {}
    # Spool by shard so a full-width hash never needs a corpus-sized in-memory table.
    scratch = TemporaryDirectory()
    partitions = [open(Path(scratch.name) / str(i), "wb") for i in range(64)]
    docs, count = [], 0
    out.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen(["git", "-C", root, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as git:
        def blob(path):
            git.stdin.write(files[path] + b"\n")
            git.stdin.flush()
            parts = git.stdout.readline().split()
            if len(parts) != 3 or parts[1] != b"blob":
                raise ValueError(f"Missing blob for {path}")
            value = git.stdout.read(int(parts[2]))
            if git.stdout.read(1) != b"\n":
                raise IOError("Incomplete blob")
            return value.decode(errors="replace")

        for path in files:
            if not path.endswith((".txt", ".tsv")):
                continue
            name = Path(path)
            language = ""
            if path.endswith(".tsv"):
                sidecar = str(name.with_suffix(".source.json"))
                if sidecar not in files:
                    continue
                meta = json.loads(blob(sidecar))
                if meta.get("schema") != "ufo-files-archive-media-transcripts/v1":
                    continue
                kind = "transcript"
                lines = (row.split("\t", 2) for row in blob(path).splitlines())
                body = "\n".join(row[2] for row in lines if len(row) == 3 and row[0].strip().isdigit())
            else:
                first, _, rest = blob(path).partition("\n")
                try:
                    meta = json.loads(first) if first.startswith("{") else {}
                except ValueError:
                    meta = {}
                if not isinstance(meta, dict):
                    meta = {}
                schema = str(meta.get("schema", ""))
                if schema in OCR:
                    kind = "ocr"
                    body = "\n".join(line for line in rest.splitlines() if not line.startswith('{"alpha_words"'))
                elif "/paired/" in path and name.name in ("translation.txt", "canonical.txt"):
                    kind = "paired-header" if schema.endswith("-search-text/v1") else "paired"
                    language = name.parent.name
                    body = rest if kind == "paired-header" else first + "\n" + rest
                else:
                    continue
            sequence = tokens(body)
            words = set(sequence)
            if not words:
                continue
            fallback = name.parents[1].name if "/paired/" in path else name.stem
            title = meta.get("source_title") or Path(str(meta.get("source_file") or fallback)).stem
            docs.append([path, str(title).replace("-", " ").replace("_", " "), kind, language])
            for word in words:
                if word not in index:
                    index[word] = bytearray()
                index[word].extend(delta(count - last.get(word, 0)))
                last[word] = count
            pairs = {zlib.crc32((left + " " + right).encode())
                     for left, right in zip(sequence, sequence[1:])}
            batches = {}
            for code in pairs:
                partition = code % len(partitions)
                if partition not in batches:
                    batches[partition] = array("I")
                batches[partition].extend((code, count))
            for partition, batch in batches.items():
                partitions[partition].write(batch.tobytes())
            count += 1
            if len(docs) == CHUNK:
                shard(out, f"docs-{(count-1)//CHUNK}.gz", docs)
                docs = []
            if count % 25000 == 0:
                print(count, flush=True)
        git.stdin.close()
    if not count:
        raise ValueError("No searchable documents")
    if docs:
        shard(out, f"docs-{(count-1)//CHUNK}.gz", docs)
    buckets = [{} for _ in range(BUCKETS)]
    for word, postings in index.items():
        bucket = int.from_bytes(hashlib.sha256(word.encode()).digest()[:2], "big") % BUCKETS
        buckets[bucket][word] = base64.b64encode(postings).decode()
    for i, bucket in enumerate(buckets):
        shard(out, f"terms-{i}.gz", bucket)
    del buckets, index, last
    for partition, file in enumerate(partitions):
        file.close()
        pairs, previous = {}, {}
        with open(file.name, "rb") as source:
            while block := source.read(1024 * 1024):
                values = array("I")
                values.frombytes(block)
                it = iter(values)
                for code, doc in zip(it, it):
                    if code not in pairs:
                        pairs[code] = bytearray()
                    pairs[code].extend(delta(doc - previous.get(code, 0)))
                    previous[code] = doc
        shards = {i: {} for i in range(partition, BUCKETS, len(partitions))}
        for code, posting in pairs.items():
            shards[code % BUCKETS][str(code)] = base64.b64encode(posting).decode()
        for bucket, entries in shards.items():
            shard(out, f"pairs-{bucket}.gz", entries)
    scratch.cleanup()
    (out / "manifest.json").write_bytes(encode(dict(schema=1, revision=commit, documents=count, chunk=CHUNK, buckets=BUCKETS, pairBits=32)))
    print(f"Indexed {count:,} records at {commit}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("revision")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repository, args.revision, args.output)

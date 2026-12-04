import base64
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zlib

from scripts.build_transcript_search import BUCKETS, build


class TranscriptSearchTests(unittest.TestCase):
    def test_indexes_pinned_content_and_keeps_metadata_out_of_results(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "repo"
            root.mkdir()
            subprocess.run(["git", "init", "-q", root], check=True)
            collection = root / "Episodes"
            collection.mkdir()
            (collection / "interview.tsv").write_text("start\tend\ttext\n1000\t2450\tSaw a luminous sphere.\n")
            (collection / "interview.source.json").write_text(json.dumps({"schema": "ufo-files-archive-media-transcripts/v1", "source_title": "Interview"}))
            (collection / "report.txt").write_text('{"schema":"ufo-files-archive-ocr/v1","engine":"metadataonly"}\nUne sphère lumineuse.')
            subprocess.run(["git", "-C", root, "add", "."], check=True)
            subprocess.run(["git", "-C", root, "-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture"], check=True)
            (collection / "report.txt").write_text("unpublished change")
            out = Path(name) / "index"
            build(root, "HEAD", out)
            self.assertEqual(json.loads((out / "manifest.json").read_text())["documents"], 2)
            def postings(term):
                bucket = int.from_bytes(hashlib.sha256(term.encode()).digest()[:2], "big") % BUCKETS
                values = json.loads(gzip.decompress((out / f"terms-{bucket}.gz").read_bytes()))
                return base64.b64decode(values.get(term, ""))
            self.assertEqual(postings("sphere"), bytes([0, 1]))
            self.assertFalse(postings("metadataonly"))
            self.assertFalse(postings("unpublished"))
            code = zlib.crc32(b"luminous sphere") & ((1 << 22) - 1)
            values = json.loads(gzip.decompress((out / f"pairs-{code % BUCKETS}.gz").read_bytes()))
            self.assertEqual(base64.b64decode(values[str(code)]), bytes([0]))

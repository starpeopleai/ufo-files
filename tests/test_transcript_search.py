import base64
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zlib

from scripts.build_transcript_search import BUCKETS, build, document_terms


class TranscriptSearchTests(unittest.TestCase):
    def test_large_text_retains_pairs_across_chunks(self):
        body = "word " * 210000 + "end"
        words, pairs = document_terms(body)
        self.assertEqual(words, {"word", "end"})
        self.assertEqual(pairs, {zlib.crc32(b"word word"), zlib.crc32(b"word end")})

    @unittest.skipUnless(shutil.which("git-lfs"), "requires Git LFS")
    def test_pinned_lfs_transcript_reaches_the_index(self):
        with tempfile.TemporaryDirectory() as name:
            repo = Path(name) / "source"
            out = Path(name) / "index"
            subprocess.run(["git", "init", "-q", repo], check=True)
            def git(*args):
                subprocess.run(["git", "-C", repo, *args], check=True, stdout=subprocess.DEVNULL)
            git("lfs", "install", "--local")
            git("lfs", "track", "*.txt")
            (repo / "Collection").mkdir()
            path = repo / "Collection/report.txt"
            path.write_text('{"schema":"ufo-files-archive-ocr/v1"}\nPulsing light.')
            git("add", ".")
            git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "data")
            path.write_text("later working copy")
            build(repo, "HEAD", out)
            doc, = json.loads(gzip.decompress((out / "docs-0.gz").read_bytes()))
            self.assertEqual(doc[0], "Collection/report.txt")
            self.assertEqual(doc[4], "lfs")
            bucket = int.from_bytes(hashlib.sha256(b"pulsing").digest()[:2], "big") % BUCKETS
            self.assertIn("pulsing", json.loads(gzip.decompress((out / f"terms-{bucket}.gz").read_bytes())))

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
            code = zlib.crc32(b"luminous sphere")
            values = json.loads(gzip.decompress((out / f"pairs-{code % BUCKETS}.gz").read_bytes()))
            self.assertEqual(base64.b64decode(values[str(code)]), bytes([0]))

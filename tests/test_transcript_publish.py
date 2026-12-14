import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.publish_transcript_search import PUBLIC, publish


class TranscriptPublishTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "index"
        self.remote = Path(tmp.name) / "remote.git"
        self.root.mkdir()
        self.git("init", "--bare", "-q", str(self.remote))
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("remote", "add", "origin", str(self.remote))
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps({"revision": "old", "documents": 1}))
        (self.root / "current.json").write_text('{"commit":"previous"}')
        (self.root / "docs-0.gz").write_bytes(b"old")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.old = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "HEAD:" + PUBLIC)
        for i, name in enumerate(["docs-0", "docs-1", "terms-0", "pairs-0"]):
            (self.root / f"{name}.gz").write_bytes(bytes([i]) * 20)
        self.manifest.write_text(json.dumps({"revision": "new", "documents": 2, "chunk": 1, "buckets": 1}))
        hook = self.remote / "hooks" / "update"
        hook.write_text("""#!/bin/sh
case "$1" in refs/heads/staging/*)
  if git cat-file -e "$3^{commit}" 2>/dev/null; then
    git rev-parse refs/heads/corpus-search-index >> seen
    n=$(wc -l < seen)
    if test "$REJECT" = persistent && test "$n" -ge 2; then exit 1; fi
    if test "$REJECT" = transient && test "$n" -eq 1; then exit 1; fi
  fi;;
esac
""")
        hook.chmod(0o755)

    def git(self, *args, remote=False):
        return subprocess.check_output(["git", *args], cwd=self.remote if remote else self.root, text=True).strip()

    def upload(self):
        with patch("scripts.publish_transcript_search.time.sleep"):
            publish(self.root, "new", "fixture", batch_bytes=25)

    def check_remote(self, attempts):
        self.assertEqual((self.remote / "seen").read_text().splitlines(), [self.old] * attempts)
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)", remote=True), PUBLIC)
        return self.git("rev-parse", PUBLIC, remote=True)

    def test_partial_uploads_never_advance_public_ref(self):
        self.upload()
        tip = self.check_remote(4)
        pointer = json.loads(self.git("show", f"{tip}:current.json", remote=True))["commit"]
        self.assertEqual(self.git("rev-parse", f"{tip}^", remote=True), pointer)
        self.assertEqual(json.loads(self.git("show", f"{pointer}:manifest.json", remote=True))["revision"], "new")
        for path in self.root.glob("*.gz"):
            self.assertEqual(self.git("rev-parse", f"{pointer}:{path.name}", remote=True),
                             self.git("hash-object", path.name))
        self.upload()
        self.assertEqual(self.check_remote(4), tip)

    def test_retry_and_cleanup(self):
        with patch.dict(os.environ, REJECT="transient"):
            self.upload()
        self.assertNotEqual(self.check_remote(5), self.old)

    def test_aborted_upload_preserves_last_complete_index(self):
        with patch.dict(os.environ, REJECT="persistent"), self.assertRaises(subprocess.CalledProcessError):
            self.upload()
        self.assertEqual(self.check_remote(4), self.old)

    def test_missing_shard_stops_before_upload(self):
        (self.root / "pairs-0.gz").unlink()
        with self.assertRaisesRegex(ValueError, "Missing transcript shard"):
            self.upload()
        self.assertFalse((self.remote / "seen").exists())

    def test_stale_base_cannot_publish(self):
        self.git("commit", "--allow-empty", "-qm", "different base")
        with self.assertRaisesRegex(ValueError, "public index advanced"):
            self.upload()
        self.assertEqual(self.git("rev-parse", PUBLIC, remote=True), self.old)

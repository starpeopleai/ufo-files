import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.publish_transcript_search import publish


class TranscriptPublishTest(unittest.TestCase):
    def test_partial_uploads_never_advance_the_public_ref(self):
        for reject in (False, True):
            with self.subTest(reject=reject), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "index"
                remote = Path(tmp) / "remote.git"
                root.mkdir()
                def git(*args, cwd=root):
                    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()
                git("init", "--bare", "-q", str(remote))
                git("init", "-q")
                git("config", "user.name", "Test")
                git("config", "user.email", "test@example.invalid")
                git("remote", "add", "origin", str(remote))
                (root / "manifest.json").write_text(json.dumps({"revision":"old","documents":1}))
                (root / "current.json").write_text('{"commit":"previous"}')
                git("add", ".")
                git("commit", "-qm", "baseline")
                old = git("rev-parse", "HEAD")
                git("push", "-q", "origin", "HEAD:refs/heads/corpus-search-index")
                for i in range(4):
                    (root / f"docs-{i}.gz").write_bytes(bytes([i]) * 20)
                (root / "manifest.json").write_text(json.dumps({"revision":"new","documents":4}))
                hook = remote / "hooks" / "update"
                hook.write_text(
                    '#!/bin/sh\ncase "$1" in refs/heads/staging/*)\n'
                    '  if git cat-file -e "$3^{commit}" 2>/dev/null; then\n'
                    '    git rev-parse refs/heads/corpus-search-index >> seen\n'
                    '    if test "$REJECT_BATCH" = yes && test "$(wc -l < seen)" -eq 2; then exit 1; fi\n'
                    '  fi;;\nesac\n'
                )
                hook.chmod(0o755)
                with patch.dict(os.environ, REJECT_BATCH="yes" if reject else "no"):
                    if reject:
                        with self.assertRaises(subprocess.CalledProcessError):
                            publish(root, "new", "fixture", batch_bytes=25)
                    else:
                        publish(root, "new", "fixture", batch_bytes=25)
                seen = (remote / "seen").read_text().splitlines()
                self.assertEqual(seen, [old] * (2 if reject else 4))
                self.assertEqual(git("for-each-ref", "--format=%(refname)", cwd=remote),
                                 "refs/heads/corpus-search-index")
                tip = git("rev-parse", "refs/heads/corpus-search-index", cwd=remote)
                if reject:
                    self.assertEqual(tip, old)
                else:
                    pointer = json.loads(git("show", f"{tip}:current.json", cwd=remote))["commit"]
                    self.assertEqual(json.loads(git("show", f"{pointer}:manifest.json", cwd=remote))["documents"], 4)
                    self.assertEqual(len([name for name in git("ls-tree", "--name-only", pointer, cwd=remote).splitlines() if name.endswith(".gz")]), 4)

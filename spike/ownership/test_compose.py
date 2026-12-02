import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIGEST = "1e89bf06610b769a8c77676c6c8d54b093a0db60f4891f2f91014829012f0e24"
RELEASE = "9572e4f3f4438a9abb2a97fb33c78e8488ad1e25"


class CompositionTest(unittest.TestCase):
    def test_overlay_is_path_independent_and_excludes_patch_backups(self) -> None:
        archive = Path(os.environ["OWNERSHIP_SOURCE_ARCHIVE"])
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), SOURCE_DIGEST)
        with tarfile.open(archive) as payload:
            original_backups = {Path(member.name).name for member in payload.getmembers() if member.name.endswith(".orig")}
        with tempfile.TemporaryDirectory(prefix="ownership test ", dir=ROOT / ".work" / "tmp") as temporary:
            overlays = []
            for name in ("first", "second path"):
                checkout = Path(temporary) / name
                subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", ROOT, checkout], check=True)
                subprocess.run(["git", "-C", checkout, "checkout", "--quiet", "--detach", RELEASE], check=True)
                (checkout / ".git" / "info" / "exclude").write_text(".work/\n")
                downloads = checkout / ".work" / "tmp" / "inputs" / "downloads"
                downloads.mkdir(parents=True)
                shutil.copyfile(archive, downloads / SOURCE_DIGEST)
                destination = checkout / "patches" / "9999-ownership.patch"
                if overlays:
                    destination.write_bytes(overlays[0])
                env = {**os.environ, "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "diff.noprefix",
                       "GIT_CONFIG_VALUE_0": "true", "GIT_CONFIG_KEY_1": "diff.renames",
                       "GIT_CONFIG_VALUE_1": "true", "GIT_EXTERNAL_DIFF": "/nonexistent/diff"}
                subprocess.run([sys.executable, "-B", ROOT / "spike" / "ownership" / "compose.py", checkout, ROOT],
                               env=env, check=True, stdout=subprocess.DEVNULL)
                overlay = destination.read_bytes()
                self.assertNotIn(str(checkout).encode(), overlay)
                for line in overlay.splitlines():
                    if line.startswith(b"diff --git ") and b".orig" in line:
                        self.assertTrue(any(name.encode() in line for name in original_backups), line)
                overlays.append(overlay)
            self.assertEqual(overlays[0], overlays[1])


if __name__ == "__main__":
    unittest.main()

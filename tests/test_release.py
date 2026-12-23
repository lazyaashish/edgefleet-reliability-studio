"""Release payload guard: stay on the explicit allowlist, never use glob uploads."""
import tempfile
import unittest
from pathlib import Path
from scripts.release import manifest,stage

class ReleaseTests(unittest.TestCase):
    def fixture(self,root):
        root.mkdir()
        (root/"release-files.txt").write_text("public.txt\nrelease-files.txt\n")
        (root/"public.txt").write_text("synthetic demo\n")
        (root/"BUILD_CHECKPOINT.md").write_text("private working checkpoint")
        (root/"runtime.db").write_bytes(b"not for release")
    def test_exact_stage_and_extras_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source";target=Path(tmp)/"staged"
            self.fixture(source)
            result=stage(source,target)
            self.assertEqual(result,manifest(target,strict=True))
            self.assertEqual({p.name for p in target.iterdir()},{"public.txt","release-files.txt"})
            (target/"unlisted.txt").write_text("not reviewed")
            with self.assertRaises(ValueError):manifest(target,strict=True)
            with self.assertRaises(ValueError):stage(source,target)
    def test_manifest_detects_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source";target=Path(tmp)/"staged"
            self.fixture(source)
            original=stage(source,target)
            (target/"public.txt").write_text("modified after inspection")
            self.assertNotEqual(original["payload_sha256"],manifest(target,strict=True)["payload_sha256"])
    def test_link_traversal_and_private_path_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source";self.fixture(source)
            for name in ("../other.txt","/absolute.txt","BUILD_CHECKPOINT.md","runtime.db",".env"):
                (source/"release-files.txt").write_text("\n".join(sorted([name,"release-files.txt"]))+"\n")
                with self.assertRaises(ValueError):manifest(source)
            (source/"release-files.txt").write_text("public.txt\nrelease-files.txt\n")
            (source/"public.txt").unlink()
            (source/"public.txt").symlink_to(source/"BUILD_CHECKPOINT.md")
            with self.assertRaises(ValueError):manifest(source)

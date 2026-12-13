"""Every entry of assets/marketing/asset-manifest.json matches its committed file (Fable review U1-094)."""
import hashlib
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class AssetManifestTests(unittest.TestCase):
    def test_every_export_matches_its_file(self):
        manifest = json.loads((ROOT / "assets/marketing/asset-manifest.json").read_text(encoding="utf-8"))
        for entry in manifest["exports"]:
            data = (ROOT / entry["file"]).read_bytes()
            self.assertEqual(entry["bytes"], len(data), entry["file"])
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest(), entry["file"])


if __name__ == "__main__":
    unittest.main()

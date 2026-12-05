"""Activating U1 Control on a new OrcaSlicer install: register_capabilities runs before the user has granted anything,
and OrcaSlicer's audit hook refuses any file write until request_permissions. 0.30.0 failed there ("Failed to activate
"U1 Control"") because tempfile.gettempdir() writes a probe file on its first call. Runs the built wheel, with no storage
folder (OrcaSlicer only answers plugin.storage() inside a callback), a fresh tempfile cache and a hook that refuses
writes before request_permissions.
Run: python3 -m unittest tests/test_activation.py -v"""

import os
import pathlib
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

WRITES = ("os.mkdir", "os.remove", "os.rename", "os.rmdir", "shutil.copyfile", "shutil.rmtree")


class _Gate:
    """Refuses writes until request_permissions, as OrcaSlicer's audit hook does for a plugin with no grants."""
    open = True   # the hook is process-wide and can't be removed: it acts only while a test closes the gate
    refused = []

    @classmethod
    def hook(cls, event, args):
        if cls.open:
            return
        if event == "open":
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            mode = args[1] if len(args) > 1 else None
            if not (flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT) or (isinstance(mode, str) and set(mode) & set("wax+"))):
                return
        elif event not in WRITES:
            return
        cls.refused.append((event, args[:2]))
        raise PermissionError('Plugin attempted audited operation "%s" without permission' % event)


sys.addaudithook(_Gate.hook)


class FreshActivation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def test_registration_writes_nothing_before_the_permission_request(self):
        orca = fakes.install_orca(preset={"name": "Snapmaker U1 (0.4 nozzle)", "printer_model": "Snapmaker U1"})

        def no_storage():
            raise RuntimeError("plugin.storage() must be called from a plugin callback")
        orca.host.plugin.storage = no_storage
        ns = fakes.load_wheel(self.artifact)
        asked = orca.request_permissions
        orca.request_permissions = lambda **kw: (setattr(_Gate, "open", True), asked(**kw))
        saved, tempfile.tempdir = tempfile.tempdir, None   # a new interpreter: the temp folder not worked out yet
        _Gate.refused, _Gate.open = [], False
        try:
            ns["U1Control"]().register_capabilities()
        finally:
            _Gate.open, tempfile.tempdir = True, saved
        self.assertEqual(_Gate.refused, [])
        grants = orca.permission_requests[-1]
        self.assertTrue(all(g.endswith("/*") and "orcaslicer_" in g for g in grants["fs_read"]) or os.name == "nt", grants)
        self.assertEqual(len(orca.registered), 7)   # SetUpU1Control too

    def test_temp_folder_follows_the_environment_without_a_probe(self):
        fakes.install_orca()
        ns = fakes.load_wheel(self.artifact)
        saved, tempfile.tempdir = tempfile.tempdir, None
        old = {n: os.environ.get(n) for n in ("TMPDIR", "TMP", "TEMP", "TEMPDIR")}
        try:
            for n in old:
                os.environ.pop(n, None)
            os.environ["TMPDIR"] = "/var/folders/xx/T/"
            if os.name != "nt":
                self.assertEqual(ns["slicer_temp_root"](), "/var/folders/xx/T/orcaslicer_%d" % os.getuid())
                del os.environ["TMPDIR"]
                self.assertEqual(ns["slicer_temp_root"](), "/tmp/orcaslicer_%d" % os.getuid())
            self.assertIsNone(tempfile.tempdir)   # nothing worked it out by probing
        finally:
            tempfile.tempdir = saved
            for n, v in old.items():
                if v is None:
                    os.environ.pop(n, None)
                else:
                    os.environ[n] = v


if __name__ == "__main__":
    unittest.main()

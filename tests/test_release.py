"""Release metadata: version, the changelog section Orca Cloud receives, and the CI and publish workflow contract."""

import json
import re
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import release_notes  # noqa: E402

PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
WORKFLOWS = ROOT / ".github" / "workflows"
PUBLISH = (WORKFLOWS / "publish-orcacloud.yml").read_text("utf-8")
CI = (WORKFLOWS / "ci.yml").read_text("utf-8")
CHANGELOG = (ROOT / "CHANGELOG.md").read_text("utf-8")
SPOOLER_RELEASE = "v0.42.0"   # the current release, on the plugin mesh (joint MeshDiscoveryTest, U1-005)
ATTEST = "actions/attest@"  # publish only: CI builds nothing to attest
PUBLISH_ONLY = (ATTEST, "actions/upload-artifact@", "actions/download-artifact@")  # the build -> publish hand-over


def job(text, name):
    """The body of one top-level job of a workflow (from its `  name:` line to the next job)."""
    match = re.search(r"(?ms)^  %s:\n(.*?)(?=^  \S|\Z)" % re.escape(name), text)
    assert match, name
    return match.group(1)


class ReleaseMetadata(unittest.TestCase):
    def test_version_is_numeric_and_has_a_dated_section(self):
        version = PROJECT["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertRegex(CHANGELOG, r"(?m)^## \[%s\] - \d{4}-\d{2}-\d{2}$" % re.escape(version))
        self.assertTrue(release_notes.section(CHANGELOG, version))

    def test_ui_package_versions_follow_the_plugin(self):
        pkg = json.loads((ROOT / "ui" / "package.json").read_text("utf-8"))
        lock = json.loads((ROOT / "ui" / "package-lock.json").read_text("utf-8"))
        self.assertEqual(pkg["version"], PROJECT["version"])
        self.assertEqual((lock["version"], lock["packages"][""]["version"]), (PROJECT["version"],) * 2)

    def test_mesh_names_the_installed_foundation(self):
        # U1-092: ui/scripts/emit.mjs writes it from the installed package on every page build
        spec = json.loads((ROOT / "ui" / "package.json").read_text("utf-8"))["dependencies"]["@orca-plugins/ui-foundation"]
        m = re.search(r"(?:#v|-)(\d+\.\d+\.\d+)(?:\.tgz)?$", spec)
        self.assertIsNotNone(m, spec)
        plugin = (ROOT / "src" / "u1control" / "plugin.py").read_text("utf-8")
        self.assertEqual(re.findall(r'(?m)^FOUNDATION = "([^"]*)"', plugin), [m.group(1)])

    def test_orca_cloud_copy_fits_the_changelog_field(self):
        full = release_notes.section(CHANGELOG, PROJECT["version"])
        footer = "\n\n... Full notes: https://github.com/bloodf/u1control/releases/tag/v%s" % PROJECT["version"]
        short = release_notes.fit(full, 3900, footer)
        self.assertLessEqual(len(short.encode("utf-8")), 3900)
        self.assertLessEqual(len(short), 4000)
        self.assertEqual(release_notes.fit(full, 0, footer), full)

    def test_section_rules(self):
        self.assertIsNone(release_notes.section(CHANGELOG, "99.0.0"))
        text = "## [2.0.0] - 2026-02-01\n- new\n\n## [1.0.0] - 2026-01-01\n- old\n"
        self.assertEqual(release_notes.section(text, "2.0.0"), "- new")


class Workflows(unittest.TestCase):
    def test_publish_runs_on_published_release_only(self):
        self.assertRegex(PUBLISH, r"(?m)^on:\n  release:\n    types: \[published\]\n")
        self.assertNotRegex(PUBLISH, r"(?m)^  (workflow_dispatch|push):")
        self.assertIn("audience=orcacloud", PUBLISH)
        self.assertIn("add-mask", PUBLISH)
        self.assertIn('"$TAG" != "v$version"', PUBLISH)
        self.assertIn("--release-tag", PUBLISH)

    def test_publish_runs_the_page_tests_like_ci(self):
        for step in ("actions/setup-node@", "browser-actions/setup-chrome@", "npm ci --ignore-scripts && npm run build",
                     "git diff --exit-code\n",
                     "python -m unittest discover -s tests", "SPOOLER_SRC:", "CHROME:"):
            self.assertIn(step, CI, step)
            self.assertIn(step, PUBLISH, step)
        for text in (CI, PUBLISH):
            self.assertRegex(text, r'WORKERS: "1"')

    def test_joint_tests_use_the_spooler_release(self):
        self.assertIn("|| '%s'" % SPOOLER_RELEASE, CI)
        self.assertEqual(re.findall(r"(?m)^\s+ref: (v[\d.]+)$", PUBLISH), [SPOOLER_RELEASE])
        self.assertNotIn("ref: main", PUBLISH)

    def test_actions_are_the_ones_ci_uses(self):
        used = lambda text: {u for u in re.findall(r"uses: (\S+)", text) if not u.startswith(PUBLISH_ONLY)}
        self.assertLessEqual(used(PUBLISH), used(CI))

    def test_generated_files_are_checked_as_a_whole_tree(self):
        # U1-076: the build rewrites more than the page (vendored foundation modules, images); none may drift.
        for text in (CI, PUBLISH, (ROOT / "docs" / "release.md").read_text("utf-8"),
                     (ROOT / "scripts" / "local_validate.sh").read_text("utf-8")):
            self.assertNotRegex(text, r"git diff --exit-code -- ")

    def test_every_action_is_pinned_by_commit(self):
        # U1-020: a moving tag lets a changed action run with the job's rights; Renovate keeps the digests current.
        for path in WORKFLOWS.glob("*.yml"):
            for ref in re.findall(r"uses: (\S+.*)", path.read_text("utf-8")):
                self.assertRegex(ref, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+(\.\d+)*$", "%s: %s" % (path.name, ref))
        renovate = json.loads((ROOT / "renovate.json").read_text("utf-8"))
        self.assertIn("helpers:pinGitHubActionDigests", renovate["extends"])

    def test_publish_job_runs_no_build_or_test_code(self):
        # U1-020: npm, Node, Chrome and the tests run without write rights; only the publish job holds them.
        self.assertRegex(PUBLISH, r"(?m)^permissions:\n  contents: read\n")
        build, publish = job(PUBLISH, "build"), job(PUBLISH, "publish")
        self.assertRegex(build, r"(?m)^    permissions:\n      contents: read\n    \S")
        self.assertNotIn("write", build)
        self.assertIn("needs: build", publish)
        for code in ("npm", "node", "chrome", "unittest", "scripts/", "actions/checkout@"):
            self.assertNotIn(code, publish.lower(), code)
        self.assertIn("sha256sum -c SHA256SUMS", publish)
        # the token only where gh runs, never in the step that holds the Orca Cloud token
        steps = re.split(r"\n      - ", publish)
        with_token = [step for step in steps if "GH_TOKEN:" in step]
        self.assertEqual(len(with_token), PUBLISH.count("GH_TOKEN:"))
        self.assertEqual(len(with_token), 3)
        for step in with_token:
            self.assertIn("gh release ", step)
            self.assertNotIn("audience=orcacloud", step)

    def test_release_becomes_latest_only_after_orca_cloud_and_reruns_send_nothing(self):
        # U1-077: created as a pre-release; the last step marks it published and makes it latest.
        publish = job(PUBLISH, "publish")
        self.assertIn("if: steps.done.outputs.published != 'true'", publish)
        self.assertLess(publish.index("orcacloud-published.txt"), publish.index("audience=orcacloud"))
        self.assertLess(publish.index("audience=orcacloud"), publish.index("--prerelease=false --latest"))
        self.assertIn("--prerelease", (ROOT / "docs" / "release.md").read_text("utf-8"))

    def test_publish_attests_the_wheel_before_uploading_it(self):
        publish = job(PUBLISH, "publish")
        for permission in ("id-token: write", "attestations: write", "artifact-metadata: write", "contents: write"):
            self.assertRegex(publish, r"(?m)^      %s" % permission)
        self.assertIn("python scripts/build.py", job(PUBLISH, "build"))
        attest = publish.index("uses: %s" % ATTEST)
        self.assertIn("with:\n          subject-path: dist/u1control_any.whl\n", publish[attest:])
        self.assertLess(publish.index("sha256sum -c SHA256SUMS"), attest)
        self.assertLess(attest, publish.index('gh release upload "$TAG"'))
        self.assertLess(publish.index('gh release upload "$TAG"'), publish.index("audience=orcacloud"))


if __name__ == "__main__":
    unittest.main()

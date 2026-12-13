"""Integration checks with disposable Git histories. No live app or network."""
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import update as manager
from update import git, Project, MAC_BRANCH, WEB_BRANCH, MAC_UPSTREAM, WEB_UPSTREAM


class UpdateTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                                      "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
                                      "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.staging = self.root / "trial"
        self.staging.mkdir()

    def fixture(self, native=False, conflict=False):
        name = "mac" if native else "web"
        slug, branch = (MAC_UPSTREAM, MAC_BRANCH) if native else (WEB_UPSTREAM, WEB_BRANCH)
        base_tag, next_tag = ("4.1.5", "4.1.6") if native else ("v0.3.5", "v0.3.7")
        path = self.root / name
        path.mkdir()
        git(path, "init", "-q", "-b", branch)
        (path / "src/lib").mkdir(parents=True)
        config = path / "src/lib/config.ts"
        config.write_text('  version: "0.3.5",\n  githubUrl: "upstream",\n')
        (path / "package.json").write_text('{\n  "version": "0.3.5",\n  "private": true\n}\n')
        (path / "shared").write_text("base\n")
        git(path, "add", ".")
        git(path, "commit", "-qm", "base")
        base = git(path, "rev-parse", "HEAD")
        git(path, "switch", "-q", "-c", "upstream-simulation")
        if not native:
            for file in (config, path / "package.json"):
                file.write_text(file.read_text().replace("0.3.5", "0.3.7"))
        if conflict:
            (path / "shared").write_text("upstream\n")
        (path / "feature").write_text("new upstream change")
        git(path, "add", ".")
        git(path, "commit", "-qm", "release")
        upstream_sha = git(path, "rev-parse", "HEAD")
        git(path, "tag", "-a", next_tag, "-m", "stable")
        git(path, "switch", "-q", branch)
        (path / "shared").write_text("mine\n")
        if not native:
            for file in (config, path / "package.json"):
                file.write_text(file.read_text().replace("0.3.5", "0.3.6").replace("upstream", "local"))
        git(path, "commit", "-qam", "custom")
        project = Project(path, branch, slug, base_tag, base)
        project.mock_release = ({"tag_name": next_tag}, upstream_sha)
        return project

    def prepare(self, project):
        def local_git(path, *args):
            original = "https://github.com/" + project.upstream + ".git"
            return git(path, *(str(project.path) if arg == original else arg for arg in args))
        with patch.object(manager, "latest", return_value=project.mock_release), patch.object(manager, "git", local_git):
            project.inspect()
            project.prepare(self.staging)
        return project

    def test_merge_and_repeat(self):
        projects = [self.prepare(self.fixture(native=True)), self.prepare(self.fixture())]
        manager.promote(projects, lambda: None)
        for p in projects:
            self.assertEqual((p.path / "shared").read_text(), "mine\n")
            self.assertTrue((p.path / "feature").is_file())
            self.assertTrue(manager.ancestor(p.path, p.head, p.candidate))
            self.assertTrue(manager.ancestor(p.path, p.sha, p.candidate))
            with patch.object(manager, "latest", return_value=p.mock_release):
                p.inspect()
                self.assertFalse(p.pending)
        web = projects[1].path
        self.assertIn("0.3.7", (web / "package.json").read_text())
        self.assertEqual((web / "src/lib/config.ts").read_text(), '  version: "0.3.7",\n  githubUrl: "local",\n')

    def test_conflict_leaves_checkout_untouched(self):
        project = self.fixture(conflict=True)
        with self.assertRaisesRegex(RuntimeError, "shared"):
            self.prepare(project)
        project.clean(project.head)
        self.assertEqual((project.path / "shared").read_text(), "mine\n")

    def test_uncommitted_changes_block_network_and_installer(self):
        p = self.fixture()
        (p.path / "unsaved").write_text("personal")
        with patch.object(manager, "latest") as api, self.assertRaisesRegex(RuntimeError, "stash"):
            p.inspect()
        api.assert_not_called()
        self.assertEqual((p.path / "unsaved").read_text(), "personal")

    def test_rollback_both_on_install_failure(self):
        projects = [self.prepare(self.fixture(native=True)), self.prepare(self.fixture())]

        def fail():
            for p in projects:
                p.clean(p.candidate)
            raise RuntimeError("installation failed")

        with self.assertRaisesRegex(RuntimeError, "installation failed"):
            manager.promote(projects, fail)
        for p in projects:
            p.clean(p.head)
            self.assertFalse((p.path / "feature").exists())
            self.assertEqual(git(p.path, "for-each-ref", "--format=%(objectname)", "refs/tnui/backups"), p.head)

    def test_partial_promotion_failure_restores_first_checkout(self):
        native, web = self.prepare(self.fixture(native=True)), self.prepare(self.fixture())
        with patch.object(web, "sync_modules", side_effect=[RuntimeError("failed"), None]):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                manager.promote((native, web), lambda: self.fail("unexpected installation"))
        native.clean(native.head)
        web.clean(web.head)

    def test_in_progress_operation_blocks_update(self):
        p = self.fixture()
        (p.path / ".git" / "MERGE_HEAD").write_text(p.initial_sha + "\n")
        with patch.object(manager, "latest") as api, self.assertRaisesRegex(RuntimeError, "Git operation"):
            p.inspect()
        api.assert_not_called()

    def test_build_failure_leaves_both_sources_and_installation_untouched(self):
        projects = [self.fixture(native=True), self.fixture()]

        def local_git(path, *args):
            remotes = {"https://github.com/" + p.upstream + ".git": str(p.path) for p in projects}
            return git(path, *(remotes.get(arg, arg) for arg in args))

        args = SimpleNamespace(dry_run=False, rebuild=False, check=False, push=True)
        with patch.object(manager, "latest", side_effect=[p.mock_release for p in projects]), \
                patch.object(manager, "git", local_git), patch.object(manager, "promote") as promote, \
                patch.object(Project, "push") as push, \
                patch.object(manager, "verify_candidate", side_effect=RuntimeError("build failed")), \
                self.assertRaisesRegex(RuntimeError, "build failed"):
            manager.update(*projects, args)
        promote.assert_not_called()
        push.assert_not_called()
        for p in projects:
            p.clean(p.head)
            self.assertFalse((p.path / "feature").exists())

    def test_unchanged_releases_skip_install_and_only_publish_on_request(self):
        projects = [self.fixture(native=True), self.fixture()]
        releases = [({"tag_name": p.initial}, p.initial_sha) for p in projects]
        for publish in (False, True):
            args = SimpleNamespace(dry_run=False, rebuild=False, check=False, push=publish)
            with patch.object(manager, "latest", side_effect=releases), \
                    patch.object(manager, "verify_candidate") as build, patch.object(manager, "promote") as install, \
                    patch.object(Project, "push") as push:
                manager.update(*projects, args)
            build.assert_not_called()
            install.assert_not_called()
            self.assertEqual(push.call_count, 2 if publish else 0)

    def test_invalid_or_moved_releases(self):
        p = self.fixture()
        for tag in ("v0.3.4", "v0.3.5", "v0.3.6-beta", "main", "../escape"):
            with patch.object(manager, "latest", return_value=({"tag_name": tag}, "a" * 40)), self.assertRaises(RuntimeError):
                p.inspect()

    def test_official_image_only(self):
        asset = {"name": "Transmission-4.1.6.dmg", "digest": "sha256:" + "a" * 64,
                 "browser_download_url": "https://github.com/transmission/transmission/releases/download/4.1.6/Transmission-4.1.6.dmg"}
        release = {"tag_name": "4.1.6", "assets": [asset]}
        self.assertEqual(manager.asset_for(release)[1], "a" * 64)
        for change in ({"digest": None}, {"browser_download_url": "https://example.invalid/release.dmg"}):
            with self.assertRaises(RuntimeError):
                manager.asset_for(dict(release, assets=[dict(asset, **change)]))


if __name__ == "__main__":
    unittest.main()

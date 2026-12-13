#!/usr/bin/env python3
"""Stage two stable releases together and install only after both pass verification."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

NATIVE = Path(__file__).resolve().parents[1]
APP = Path("/Applications/Transmission.app")
MAC_BRANCH = "codex/native-macos-groups"
WEB_BRANCH = "codex/native-groups-mobile"
MAC_UPSTREAM = "transmission/transmission"
WEB_UPSTREAM = "hisproc/transmission-next-ui"
VERSION = re.compile(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
SHA = re.compile(r"[a-f0-9]{40}")
SIGNER = 'anchor apple generic and certificate leaf[subject.OU] = "5DPYRBHEAR"'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(cwd, *args, capture=True, **kwargs):
    result = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE if capture else None,
                            check=True, **kwargs)
    return result.stdout.strip() if capture else None


def git(path, *args):
    return run(path, "git", *args)


def version(tag):
    match = VERSION.fullmatch(tag)
    require(match, f"Unsupported stable release tag {tag!r}")
    return tuple(map(int, match.groups()))


def ancestor(path, older, newer):
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=path).returncode == 0


def find_web(sibling):
    # The active fork branch can live in a separate Codex worktree.
    listing = git(sibling, "worktree", "list", "--porcelain", "-z")
    for record in listing.split("\0\0"):
        fields = record.split("\0")
        if "branch refs/heads/" + WEB_BRANCH in fields:
            return Path(fields[0][len("worktree "):])
    raise RuntimeError(f"Check out {WEB_BRANCH} or pass --web-ui PATH")


def latest(slug):
    release = json.loads(run(None, "gh", "api", "--hostname", "github.com", f"repos/{slug}/releases/latest"))
    require(release["draft"] is False and release["prerelease"] is False, f"Unstable release for {slug}")
    tag = release["tag_name"]
    version(tag)
    ref = "refs/tags/" + tag
    url = f"https://github.com/{slug}.git"
    lines = run(None, "git", "ls-remote", "--tags", url, ref, ref + "^{}").splitlines()
    tags = {key: sha for sha, key in (line.split() for line in lines)}
    sha = tags.get(ref + "^{}", tags.get(ref, ""))
    require(SHA.fullmatch(sha), f"No commit for {slug} {tag}")
    return release, sha


def version_only_conflict(path, name, release_tag):
    # The local 0.3.6 bump predates the next upstream release. Remove only
    # that version-line difference, then require a clean three-way merge.
    pattern = {"package.json": r'  "version": "([0-9.]+)",',
               "src/lib/config.ts": r'  version: "([0-9.]+)",'}.get(name)
    if not pattern:
        return False
    blobs = []
    for stage in (1, 2, 3):
        data = subprocess.run(["git", "show", f":{stage}:{name}"], cwd=path, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if data.returncode:
            return False
        blobs.append(data.stdout)
    matches = [list(re.finditer("^" + pattern + "$", blob, re.M)) for blob in blobs]
    if any(len(row) != 1 for row in matches):
        return False
    base, ours, theirs = [row[0].group(1) for row in matches]
    if (base, ours) != ("0.3.5", "0.3.6") or version(theirs) != version(release_tag) or version(theirs) < version(ours):
        return False
    for i in (0, 1):
        blobs[i] = blobs[i].replace(matches[i][0].group(), matches[2][0].group(), 1)
    with tempfile.TemporaryDirectory() as work:
        files = [Path(work) / str(i) for i in range(3)]
        for file, text in zip(files, blobs):
            file.write_text(text)
        result = subprocess.run(["git", "merge-file", "-p", files[1], files[0], files[2]],
                                stdout=subprocess.PIPE, text=True)
    if result.returncode:
        return False
    (path / name).write_text(result.stdout)
    git(path, "add", "--", name)
    return True


@dataclass
class Project:
    path: Path
    branch: str
    upstream: str
    initial: str
    initial_sha: str
    head: str = ""
    candidate: str = ""
    stage: Path = None
    release: dict = None
    sha: str = ""

    def clean(self, expected):
        require(git(self.path, "branch", "--show-current") == self.branch,
                f"Expected {self.path} on {self.branch}")
        require(git(self.path, "rev-parse", "HEAD") == expected, f"{self.path} changed during update")
        metadata = Path(git(self.path, "rev-parse", "--absolute-git-dir"))
        for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer", "BISECT_LOG"):
            require(not (metadata / state).exists(), f"Finish the Git operation in {self.path} before updating.")
        require(not git(self.path, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none"),
                f"Commit or stash local edits in {self.path} first.")

    def inspect(self):
        self.head = self.candidate = git(self.path, "rev-parse", "HEAD")
        self.clean(self.head)
        self.release, self.sha = latest(self.upstream)
        tag = self.release["tag_name"]
        previous, pinned = self.initial, self.initial_sha
        note = git(self.path, "log", "-1", "--first-parent", "--grep=^TNUI-Upstream: ", "--format=%B")
        if note:
            mark = re.search(r"^TNUI-Upstream: (\S+) ([a-f0-9]{40})$", note, re.M)
            require(mark, "Invalid release record")
            previous, pinned = mark.groups()
        require(ancestor(self.path, pinned, self.head), f"Missing fork history for {self.branch}")
        require(version(tag) >= version(previous), f"Refusing a downgrade from {previous} to {tag}")
        if version(previous) == version(tag):
            require(pinned == self.sha, f"Release tag {tag} moved. Review it manually.")
        self.base = pinned
        self.pending = self.sha != pinned and not self.contains(self.sha)
        print(f"{self.upstream}: {previous} → {tag} ({self.sha[:10]})", flush=True)
        print(f"https://github.com/{self.upstream}/releases/tag/{tag}")
        if self.pending:
            # Print plain text only. Release notes are untrusted.
            notes = self.release.get("body") or ""
            print("".join(c for c in notes[:1800] if c.isprintable() or c == "\n"))

    def contains(self, sha):
        known = subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], cwd=self.path,
                               stderr=subprocess.DEVNULL).returncode == 0
        return known and ancestor(self.path, sha, self.head)

    def prepare(self, directory):
        self.stage = directory / self.upstream.split("/")[1]
        git(directory, "clone", "--quiet", "--no-hardlinks", "--single-branch", "--no-tags",
            "--branch", self.branch, self.path, self.stage)
        require(git(self.stage, "rev-parse", "HEAD") == self.head, "Checkout changed during cloning")
        if not self.pending:
            return
        tag = self.release["tag_name"]
        git(self.stage, "fetch", "--no-tags", "--no-recurse-submodules",
            f"https://github.com/{self.upstream}.git", "refs/tags/" + tag)
        require(git(self.stage, "rev-parse", "FETCH_HEAD^{commit}") == self.sha, "Release tag changed during fetch")
        require(ancestor(self.stage, self.base, self.sha), "Divergent upstream release history. Review manually.")
        self.merge(tag)

    def merge(self, tag):
        print(git(self.stage, "diff", "--shortstat", self.base, self.sha))
        proc = subprocess.run(["git", "merge", "--no-ff", "--no-commit", self.sha], cwd=self.stage,
                              stdout=subprocess.PIPE, text=True)
        if proc.returncode:
            conflicts = git(self.stage, "diff", "--name-only", "--diff-filter=U").splitlines()
            require(conflicts and (self.stage / ".git/MERGE_HEAD").exists(), "Git merge failed: " + proc.stdout.strip())
            if self.upstream == WEB_UPSTREAM:
                conflicts = [f for f in conflicts if not version_only_conflict(self.stage, f, tag)]
            require(not conflicts, f"{self.upstream} {tag} needs a manual merge: " + ", ".join(conflicts))
        if self.upstream == WEB_UPSTREAM:
            require(not git(self.stage, "ls-files", ".github/workflows", "docker-compose.yml"),
                    "Review reintroduced deployment files before merging")
        git(self.stage, "diff", "--cached", "--check")
        git(self.stage, "commit", "-m", f"Merge {self.upstream} stable {tag}",
            "-m", f"TNUI-Upstream: {tag} {self.sha}")
        self.candidate = git(self.stage, "rev-parse", "HEAD")
        require(ancestor(self.stage, self.head, self.candidate) and ancestor(self.stage, self.sha, self.candidate),
                "Candidate is missing required history")

    def sync_modules(self):
        if self.upstream == MAC_UPSTREAM:
            git(self.path, "submodule", "sync", "--recursive")
            git(self.path, "submodule", "update", "--init", "--recursive", "--depth", "1", "--jobs", "6")

    def push(self):
        repo = "szekeresgabor/" + self.upstream.split("/")[1]
        url = git(self.path, "remote", "get-url", "--push", "--all", "origin")
        require(url in (f"https://github.com/{repo}.git", f"git@github.com:{repo}.git"),
                f"Refusing unexpected push destination for {repo}")
        self.clean(self.candidate)
        git(self.path, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
            "push", "origin", self.candidate + ":refs/heads/" + self.branch)


def asset_for(release):
    version(release["tag_name"])
    name = "Transmission-" + release["tag_name"].lstrip("v") + ".dmg"
    assets = [a for a in release["assets"] if a["name"] == name]
    require(len(assets) == 1, "Missing official Mac release image")
    asset = assets[0]
    url = f"https://github.com/{MAC_UPSTREAM}/releases/download/{release['tag_name']}/{name}"
    require(asset["browser_download_url"] == url, "Unexpected Mac release download URL")
    require(re.fullmatch("sha256:[0-9a-f]{64}", asset.get("digest") or ""), "Missing SHA-256 release digest")
    return url, asset["digest"][7:]


@contextmanager
def resources(directory, release):
    installed = plistlib.loads((APP / "Contents/Info.plist").read_bytes())
    wanted = release["tag_name"].lstrip("v")
    require(version(installed["CFBundleShortVersionString"]) <= version(wanted), "Installed app is newer than the release")
    if installed["CFBundleShortVersionString"] == wanted:
        yield APP
        return
    url, digest = asset_for(release)
    image = directory / "upstream.dmg"
    run(directory, "/usr/bin/curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
        "--retry", "2", "--max-time", "300", "--output", image, url)
    require(hashlib.sha256(image.read_bytes()).hexdigest() == digest, "Mac image checksum mismatch")
    mount = directory / "resources"
    mount.mkdir()
    run(directory, "/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, image,
        stdin=subprocess.DEVNULL)
    try:
        app = mount / "Transmission.app"
        require(not app.is_symlink() and app.is_dir(), "Missing application on image")
        run(directory, "/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + SIGNER, app)
        yield app
    finally:
        run(directory, "/usr/bin/hdiutil", "detach", mount)


def verify_candidate(directory, native, web):
    for tool in ("node", "pnpm", "cmake", "ninja"):
        require(shutil.which(tool), f"Missing {tool}. See docs/Mac-Groups-RPC.md for build requirements.")
    print("Installing locked dependencies and running web tests…", flush=True)
    run(web.stage, "pnpm", "install", "--frozen-lockfile", "--ignore-scripts", capture=False)
    for task in ("lint", "typecheck", "test", "test:installer"):
        run(web.stage, "pnpm", "run", task, capture=False)
    git(native.stage, "submodule", "update", "--init", "--recursive", "--depth", "1", "--jobs", "6")
    output = directory / "output"
    print("Building the Mac client and running native tests…", flush=True)
    with resources(directory, native.release) as donor:
        run(native.stage, "./build-macos-groups.sh", "--web-ui", web.stage, "--resources", donor,
            "--output", output, "--with-tests", capture=False)
    bundle = output / "Release/Transmission.app"
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    require(info["TNUIResourceVersion"] == native.release["tag_name"].lstrip("v"), "Unexpected candidate release")
    require(info["TNUISourceRevision"] == git(native.stage, "rev-parse", "--short", "HEAD"),
            "Unexpected source revision")
    html = (web.stage / "dist/index.html").read_bytes()
    require(html == (bundle / "Contents/Resources/public_html/index.html").read_bytes(), "Embedded frontend mismatch")
    if os.getenv("TNUI_TEST_MOBILE") == "1":
        run(web.stage, "pnpm", "run", "test:mobile", capture=False)
    for project in (native, web):
        require(git(project.stage, "rev-parse", "HEAD") == project.candidate, "Candidate changed during build")
        require(not git(project.stage, "status", "--porcelain", "--untracked-files=no"), "Build changed tracked files")
    return bundle


def promote(projects, install):
    # Keep both starting commits reachable. Download all candidate objects
    # before advancing either working copy.
    transaction = uuid.uuid4().hex
    changed = [p for p in projects if p.candidate != p.head]
    for p in projects:
        p.clean(p.head)
        if p in changed:
            git(p.path, "fetch", "--no-tags", "--no-recurse-submodules", str(p.stage), "HEAD")
            require(git(p.path, "rev-parse", "FETCH_HEAD") == p.candidate, "Fetched unexpected candidate")
            git(p.path, "update-ref", "refs/tnui/backups/" + transaction, p.head)
    if changed:
        print("Saved original Git commits at refs/tnui/backups/" + transaction, flush=True)
    attempted = []
    try:
        for p in changed:
            p.clean(p.head)
            attempted.append(p)
            git(p.path, "merge", "--ff-only", "--no-overwrite-ignore", p.candidate)
            p.sync_modules()
        for p in projects:
            p.clean(p.candidate)
        install()
    except BaseException:
        for p in reversed(attempted):
            try:
                current = git(p.path, "rev-parse", "HEAD")
                if current == p.head:
                    continue
                require(current == p.candidate and git(p.path, "branch", "--show-current") == p.branch,
                        "Checkout changed concurrently")
                require(not git(p.path, "status", "--porcelain", "--ignore-submodules=all"),
                        "Working copy changed concurrently")
                # Only reverse our own clean fast-forward. Never discard edits.
                git(p.path, "reset", "--keep", p.head)
                p.sync_modules()
                p.clean(p.head)
                print("Restored " + p.branch, flush=True)
            except Exception as error:
                print(f"Review {p.path} manually. Saved commit {p.head}. {error}", file=sys.stderr)
        raise


def update(native, web, args):
    projects = (native, web)
    for p in projects:
        p.inspect()
    pending = any(p.pending for p in projects)
    if not pending and not args.dry_run and not args.rebuild:
        print("Both stable releases are already included. No restart needed.")
    else:
        with tempfile.TemporaryDirectory(prefix="transmission-update-") as tmp:
            directory = Path(tmp)
            for p in projects:
                p.prepare(directory)
            if args.check:
                print("Merge check passed. No changes applied.")
                return
            bundle = verify_candidate(directory, native, web)
            if args.dry_run:
                print("Build and tests passed. No changes applied.")
                return
            def install():
                run(native.path, sys.executable, native.path / "install-macos-groups.py",
                    "--build", bundle, capture=False)
            promote(projects, install)
            print("Local update installed and verified.", flush=True)
    if args.push:
        print("Publishing both branches without force. A push failure leaves the local update intact.", flush=True)
        for p in projects:
            p.push()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-ui", type=Path, help="Checkout of the companion web branch")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check stable releases and trial merges only")
    mode.add_argument("--dry-run", action="store_true", help="Build and test both forks without installing or publishing")
    mode.add_argument("--rebuild", action="store_true", help="Build and install even when the upstream releases are unchanged")
    parser.add_argument("--push", action="store_true", help="Also push these two fork branches after success")
    args = parser.parse_args()
    require(not (args.push and (args.check or args.dry_run)), "Checks cannot publish changes")
    require(sys.platform == "darwin" and os.getuid() != 0, "Use a regular macOS account")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    tools = NATIVE / "build/local-tools"
    os.environ["PATH"] = os.pathsep.join([str(tools / "cmake/data/bin"), str(tools / "bin"), os.environ["PATH"],
        "/Applications/GitHub Desktop.app/Contents/Resources/app/git/libexec/git-core"])
    for tool in ("git", "gh"):
        require(shutil.which(tool), f"Missing {tool}")
    source = args.web_ui.resolve() if args.web_ui else find_web(NATIVE.parent / "transmission-next-ui")
    native = Project(NATIVE, MAC_BRANCH, MAC_UPSTREAM, "4.1.5", "004527f8d1e96dd853a041fa56a88f699201ed79")
    web = Project(source, WEB_BRANCH, WEB_UPSTREAM, "v0.3.5", "10b9471654bedc12f17c60d581d4db4b4369c660")
    lock = Path(git(NATIVE, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "tnui-update.lock"
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        update(native, web, args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, KeyError) as error:
        print("Update stopped:", error, file=sys.stderr)
        sys.exit(1)

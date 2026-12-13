#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replace the local Mac app atomically with a verified build or a saved original."""
import argparse
import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import time

APP = Path("/Applications/Transmission.app")
SUPPORT = Path.home() / "Library/Application Support"
PROFILE = SUPPORT / "Transmission"
STORAGE = SUPPORT / "Transmission Next UI"
BACKUPS = STORAGE / "native-backups"
BUNDLE = "org.m0k.transmission"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args):
    return subprocess.check_output(args, timeout=90)


def plist(path):
    return plistlib.loads(path.read_bytes())


def verify(app, require_ui):
    check(not app.is_symlink() and app.is_dir(), "Expected an application directory")
    command("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
    info = plist(app / "Contents/Info.plist")
    version = info.get("CFBundleShortVersionString", "")
    check(info.get("CFBundleIdentifier") == BUNDLE and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
          and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", info.get("CFBundleVersion", "")),
          "Unexpected application version or identifier")
    html = (app / "Contents/Resources/public_html/index.html").read_bytes()
    if require_ui or "TNUIWebSHA256" in info:
        check(info.get("TNUIResourceVersion") == version and info.get("TNUIWebSHA256") == hashlib.sha256(html).hexdigest()
              and b"<title>Transmission Next UI</title>" in html, "Missing or invalid embedded Next UI")
    else:
        command("/usr/bin/codesign", "-v", '-R=anchor apple generic and certificate leaf[subject.OU] = "5DPYRBHEAR"', app)
    return html, "TNUIWebSHA256" in info


def running(quit_app=False):
    # Refuse to close a different copy, and respect cancellation in the native quit dialog.
    script = """
    ObjC.import('AppKit')
    function run() {
        const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('org.m0k.transmission')
        const count = Number(String(apps.count))
        if (count === 0) return 'stopped'
        const app = apps.objectAtIndex(0)
        if (count !== 1 || ObjC.unwrap(app.bundleURL.path) !== '/Applications/Transmission.app') return 'conflict'
        if (!QUIT_APP) return 'running'
        if (!app.terminate) return 'denied'
        return 'requested'
    }"""
    status = command("/usr/bin/osascript", "-l", "JavaScript", "-e",
                     script.replace("QUIT_APP", "true" if quit_app else "false")).strip()
    if quit_app and status == b"requested":
        for _ in range(90):
            time.sleep(0.5)
            if not running():
                return False
    check(status in (b"stopped", b"running"), "Unable to close the selected app safely")
    return status == b"running"


def swap(path):
    # Both bundles are on the same volume. RENAME_SWAP is defined by macOS sys/stdio.h.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(APP), os.fsencode(path), 2):
        raise OSError(ctypes.get_errno(), "Atomic application swap failed")


def verify_server(port, html, native, expected, restricted):
    token = ""
    def request(method, path, body=None):
        nonlocal token
        for _ in range(2):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request(method, "/transmission/" + path, json.dumps(body) if body else None,
                             {"X-Transmission-Session-Id": token, "Content-Type": "application/json"})
                res = conn.getresponse()
                data = res.read()
                if res.status == 409:
                    token = res.getheader("X-Transmission-Session-Id", "")
                    continue
                if restricted and res.status in (401, 403):
                    return None
                check(res.status == 200, "Unexpected local HTTP response " + str(res.status))
                return data
            finally:
                conn.close()
        raise RuntimeError("RPC handshake failed")

    for _ in range(50):
        try:
            page = request("GET", "web/")
            break
        except (OSError, http.client.HTTPException):
            time.sleep(0.4)
    else:
        raise RuntimeError("No response from Transmission")
    if page is None:
        print("Authentication or access rules require manual browser verification.")
        return
    check(page == html, "The served page differs from the bundled UI")
    if not native:
        return
    def rpc(method, **params):
        raw = request("POST", "rpc", dict(jsonrpc="2.0", id=1, method=method, params=params))
        check(raw is not None, "Local RPC verification denied")
        result = json.loads(raw)
        check("result" in result, "RPC verification failed for " + method)
        return result["result"]
    for _ in range(20):
        data = json.loads(request("POST", "rpc", dict(jsonrpc="2.0", id=2, method="macos_groups", params={"action": "get"})))
        if "result" in data:
            break
        time.sleep(0.5)
    check("result" in data, "Native groups unavailable")
    groups = data["result"]
    observed = {row["hash"].lower(): row["group"] for row in groups["assignments"]}
    actual = {t["hash_string"].lower() for t in rpc("torrent_get", fields=["hash_string"])["torrents"]}
    check(set(expected) == actual, "Transfer list changed after restart")
    check(all(observed.get(key, -1) == value for key, value in expected.items()), "Group membership changed after restart")
    print("Verified embedded Next UI,", len(groups["groups"]), "groups and", len(actual), "transfer assignments")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--build", type=Path, default=Path(__file__).resolve().parent / "build/local-groups/Release/Transmission.app")
    source.add_argument("--restore", type=Path, help="Restore the app from a native backup directory. Keep current data.")
    parser.add_argument("--launch", action="store_true", help="Launch and verify even when initially stopped")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    check(sys.platform == "darwin" and os.getuid() != 0, "Run as a regular macOS user")
    os.umask(0o077)
    for path in (PROFILE, STORAGE, BACKUPS):
        check(not path.is_symlink() and (not path.exists() or path.is_dir() and path.stat().st_uid == os.getuid()),
              "Unexpected storage path " + str(path))
    check(not os.path.lexists(PROFILE / "public_html"), "An override would hide the built-in UI. Review public_html first.")
    for name in ("CLUTCH_HOME", "TRANSMISSION_WEB_HOME", "TRANSMISSION_HOME"):
        launch = subprocess.run(["/bin/launchctl", "getenv", name], capture_output=True)
        check(not os.getenv(name) and not launch.stdout.strip(), "Detected override " + name)
    verify(APP, False)
    active = running()
    check(os.access(APP.parent, os.W_OK), "Applications is not writable by this account")
    if args.restore:
        check(args.restore.resolve().parent == BACKUPS.resolve(), "Use a native backup under " + str(BACKUPS))
        check((args.restore / "Transmission.zip").is_file(), "No app archive in this backup")
    else:
        verify(args.build, True)
    print("Verified input. Running app:", active, flush=True)
    if args.dry_run:
        return
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=BACKUPS))
    print("Backup:", backup, flush=True)
    with tempfile.TemporaryDirectory(prefix=".tnui-", dir=APP.parent) as temp:
        target = Path(temp) / "Transmission.app"
        if args.restore:
            command("/usr/bin/ditto", "-x", "-k", args.restore / "Transmission.zip", temp)
        else:
            command("/usr/bin/ditto", args.build, target)
        html, native = verify(target, not args.restore)
        command("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", APP, backup / "Transmission.zip")
        command("/usr/bin/unzip", "-tq", backup / "Transmission.zip")
        switched = False
        try:
            if active:
                running(True)
            check(not running(), "Another Transmission process is running")
            command("/usr/bin/ditto", PROFILE, backup / "Transmission")
            prefs = command("/usr/bin/defaults", "export", BUNDLE, "-")
            (backup / "preferences.plist").write_bytes(prefs)
            settings = plist(APP / "Contents/Resources/Defaults.plist")
            settings.update(plistlib.loads(prefs))
            history = backup / "Transmission/Transfers.plist"
            rows = plist(history) if history.exists() else []
            expected = {r["TorrentHash"].lower(): r.get("GroupValue", -1) for r in rows}
            print("Saved profile with", len(expected), "transfers", flush=True)
            swap(target)
            switched = True
            verify(APP, native)
            if active or args.launch:
                command("/usr/bin/open", "-g", APP)
                time.sleep(2)
                check(running(), "Application did not launch")
                if settings.get("RPC"):
                    verify_server(settings["RPCPort"], html, native, expected,
                                  settings.get("RPCAuthorize") or settings.get("RPCUseWhitelist"))
                check(running(), "Application exited during verification")
        except BaseException:
            if switched:
                if running():
                    running(True)
                swap(target)
                print("Restored previous application. Profile backup retained.", flush=True)
            if (active or args.launch) and not running():
                command("/usr/bin/open", "-g", APP)
            raise
    print("Installed", APP, flush=True)


if __name__ == "__main__":
    main()

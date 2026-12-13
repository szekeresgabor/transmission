# Native Mac groups for Transmission Next UI

This branch is based on Transmission 4.1.5. It adds two optional JSON-RPC 2.0 methods to the existing remote access server. Only the Mac app registers the handler. No additional port, credential store or background process is required. Every authorized RPC user can see and edit group names, colors, paths, rules and assignments. Restrict Remote Access to trusted clients.

## Update both forks

Run the following command as the regular Mac user to update the two local branches, install the app with Next UI embedded and publish to both personal forks.

```sh
./update-transmission.sh --push
```

Use a complete Git history and clean working copies. Keep this checkout on `codex/native-macos-groups` and the sibling [transmission-next-ui](https://github.com/szekeresgabor/transmission-next-ui/tree/codex/native-groups-mobile) on `codex/native-groups-mobile`. The command locates the web branch even in a linked worktree. Pass `--web-ui /path/to/checkout` to select it explicitly. Both checkouts contain a launcher. The implementation lives in this repository.

Install the build tools below, use Node.js 24+ with pnpm 11, configure a Git commit identity and authenticate GitHub CLI with `gh auth login`. Start with Transmission installed in `/Applications`. Remove any web override before installing an integrated build.

| Command | Behavior |
| --- | --- |
| `./update-transmission.sh --check` | Report the latest stable versions, show release links and try pending merges in temporary clones. |
| `./update-transmission.sh --dry-run` | Also build and test both forks, even if current. Leave the app, branches and remotes alone. |
| `./update-transmission.sh` | Apply tested updates locally. Skip installation and restart if both releases are already included. |
| `./update-transmission.sh --rebuild` | Build, test and install even when the upstream releases are unchanged. |

Add `--push` to a local update or rebuild to publish both branches to their respective `szekeresgabor` origins. This includes outstanding local commits even on a run with no new release. Each push is separate and uses normal Git fast-forward checks. If one fails, the local update and any successful push remain in place. Resolve the reported error and rerun with `--push`.

The updater checks the latest stable GitHub release of each original project, pins the commit behind its tag and checks the previous release history. It rejects downgrades and moved recorded tags. It merges into temporary copies of the personal branches. For the initial web version bump it can reconcile just the version lines in `package.json` and `src/lib/config.ts`. Unresolved conflicts stop the update and list the affected files. Resolve such conflicts in a reviewed merge of the indicated upstream tag, commit the result, then run `./update-transmission.sh --rebuild` to verify and install it.

The trial build runs web lint, type checks, unit and installer tests, native RPC and Mac group tests, signature checks and a comparison of the embedded web entry point. Set `TNUI_TEST_MOBILE=1` for the optional browser smoke test with its Playwright prerequisites. A newer native release requires an official matching Mac image with a GitHub SHA-256 digest and a valid Transmission developer signature. Changes to upstream build requirements, assets or APIs may require manual adaptation.

After verification each changed checkout gets a local backup ref under `refs/tnui/backups/` and advances to the tested merge commit. The installer below handles app and profile backups. On failure the updater attempts to return clean branches to their original commits. Concurrent changes stop that rollback for the affected checkout. Inspect the printed commit and backup ref before resuming. Run the updater tests offline with `/usr/bin/python3 -B macos-updater/test_update.py -v`.

## Local build

The local build uses Apple Command Line Tools, the macOS SDK, CMake, Ninja, Node.js and pnpm. Start with a signed Transmission 4.1.5 (14718.1.599) app and a matching Next UI checkout containing the native group support. The build reuses the compiled Mac interface resources, Sparkle framework and Quick Look components from that version. It builds the main executable and libtransmission from this branch. Changes to XIB files, image assets or Quick Look itself require the full [upstream Xcode build](Building-Transmission.md).

```sh
git clone --branch codex/native-macos-groups --recurse-submodules https://github.com/szekeresgabor/transmission.git
cd transmission
# Optional when CMake and Ninja are unavailable on PATH
python3 -m pip install --target build/local-tools --only-binary=:all: cmake==4.5.1 ninja==1.13.2
./build-macos-groups.sh --web-ui ../transmission-next-ui --dry-run
./build-macos-groups.sh --web-ui ../transmission-next-ui
```

The builder defaults to a sibling web checkout. Pass --resources with the path of a matching app if needed. The default resource source is /Applications/Transmission.app. The builder checks the app signature and version, builds Next UI and places it directly in Contents/Resources/public_html before local ad-hoc signing. The result is build/local-groups/Release/Transmission.app. This build has a local identity and may prompt again for macOS permissions. The fork declines Sparkle checks. Use the coordinated updater above for upstream fixes.

## Install and restore

Run as the regular user who owns the profile. Check the build first. Installation replaces the app at /Applications/Transmission.app. It closes the running app normally, backs up the app, preferences and transfer profile, then swaps bundles on the same volume. Running transfers pause briefly. The installer refuses unmanaged web overrides and unexpected copies. Remove any managed external override with the web checkout's uninstall.sh first. Never run multiple copies on the same profile.

```sh
# Build and install in one step
./build-macos-groups.sh --web-ui ../transmission-next-ui --install

# Alternatively install an already built app
/usr/bin/python3 install-macos-groups.py --dry-run
/usr/bin/python3 install-macos-groups.py
```

The installer reopens a previously running app, or accepts --launch when stopped. With accessible Remote Access it compares the served HTML, native assignments and transfer hashes against saved history. An authentication challenge requires manual verification in an authorized browser. A failed launch or failed data comparison triggers a rollback of the application bundle. The profile backup remains separate.

Each backup is a private directory under `~/Library/Application Support/Transmission Next UI/native-backups/`. It contains Transmission.zip, preferences.plist and the Transmission profile folder. Keep these private. Use the directory printed during installation to restore the previous application while preserving current data.

```sh
/usr/bin/python3 install-macos-groups.py --restore "/path/to/backup" --dry-run
/usr/bin/python3 install-macos-groups.py --restore "/path/to/backup"
```

The restored application serves its own bundled web UI again. Restoring settings or transfer history separately would overwrite subsequent changes and is outside the automatic restore operation.

## RPC contract

Use single requests with a JSON-RPC id at the configured RPC endpoint. Send the usual Transmission session header and credentials. This branch uses the existing HTTP authentication, host and IP checks. The group model runs on the main queue. Replies resume on the session thread.

```json
{"jsonrpc":"2.0","id":1,"method":"macos_groups","params":{"action":"get"}}
```

The result contains a volatile string `revision`, ordered `groups` and `assignments` keyed by torrent hash. Each group has integer `id`, `name`, sRGB `color`, optional folder `directory` (null when disabled), `automatic` and `rule`. A missing assignment means no group. Use the latest revision for all writes. Group edits and restarts invalidate it, since the Mac can reuse deleted IDs. Concurrent assignments to the same torrent use the last accepted write. Refresh after errors.

| Action | Additional parameters |
| --- | --- |
| create | name, #rrggbb color, absolute Mac directory or null |
| update | group ID in group, plus the same fields as create |
| move | group, zero-based position |
| delete | group |
| assign | group or -1, non-empty hashes array |

For create and update, omit rule fields to preserve existing rules, or send both `automatic` and `rule`. A null rule with false clears the rule. The existing native allowlisted schema supports compound predicates and comparisons using name, comment, flatFileList.name and allTrackersFlat. Remote edits additionally require nonempty strings of up to 512 characters, matching collection modifiers and compilable regex patterns. The Mac evaluates the first matching enabled group. Use short, trusted expressions. No predicate format string is evaluated from the network.

`macos_torrent_add` takes the standard add inputs (filename or metainfo, optional files_wanted and files_unwanted) plus revision, group, download_dir and paused. Use -1 for an explicit ungrouped transfer. The app validates the choice after URL retrieval, adds paused, applies manual group and folder and honors paused. A duplicate leaves the existing torrent alone. If the catalog changes during creation, check for a paused ungrouped transfer before retrying. Use the ordinary add method for automatic assignment. Reassigning an existing torrent never requests a file move. Moving data needs a separate explicit set-location request.

Group definitions stay in the native GroupDicts preferences. Assignments stay in the normal transfer history with two flags for manual choices across restarts. There is no label mapping or separate group file. The web client can be removed independently.

## Local checks

```sh
cmake -S . -B build/check -G Ninja -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DENABLE_TESTS=ON -DENABLE_MAC=ON -DENABLE_GTK=OFF -DENABLE_QT=OFF -DENABLE_DAEMON=OFF -DENABLE_UTILS=OFF -DREBUILD_WEB=OFF
cmake --build build/check --target libtransmission-test
build/check/tests/libtransmission/libtransmission-test --gtest_filter='RpcTest.*'
clang++ -std=c++20 -fobjc-arc -fmodules -I. -Imacosx -framework AppKit tests/macosx/GroupsRPCTest.mm macosx/GroupsController.mm macosx/NSMutableArrayAdditions.mm -o build/check/NativeGroupsTests
build/check/NativeGroupsTests
```

The AppKit test uses a unique preference suite and test transfers. The C++ tests use the test session and a substitute callback. For end-to-end testing, use a separate profile with the bundled web client, add a paused test torrent, compare both editors, test a duplicate, reorder rules, and verify manual choices after restarting. Test file moves only with disposable data.

# Native Mac groups for Transmission Next UI

This branch is based on Transmission 4.1.5. It adds two optional JSON-RPC 2.0 methods to the existing remote access server. Only the Mac app registers the handler. No additional port, credential store or background process is required. Every authorized RPC user can see and edit group names, colors, paths, rules and assignments. Restrict Remote Access to trusted clients.

## Local build

Use a Mac that can run Xcode 26 or newer with the full macOS SDK and Interface Builder tools. Command Line Tools alone can compile the model check below. Start from a clean checkout with the pinned submodules.

```sh
git clone --branch codex/native-macos-groups --recurse-submodules https://github.com/szekeresgabor/transmission.git
cd transmission
./build-macos-groups.sh --dry-run
./build-macos-groups.sh
```

The helper targets the Xcode project and requests local ad-hoc signing. It checks for the executable and bundled stock UI, then verifies the signature. It stops on build or signing errors. The expected output is `build/local-groups/Release/Transmission.app`. If Xcode requires a signing team, review the target signing settings in Xcode. See the [upstream build notes](Building-Transmission.md). The full app build and signing still need verification on a Mac with Xcode.

**Test in a separate macOS user account first.** The app intentionally uses the original bundle identifier and preferences. Two copies in one account share settings, transfers and download paths. Never run both on one profile. Use disposable downloads and a different RPC port for testing. Keep a backup of the regular account's Transmission preferences and Application Support folder with the app closed before any switch. The fork declines Sparkle checks to avoid replacing the extension. Review security fixes upstream and rebuild manually.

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

The AppKit test uses a unique preference suite and test transfers. The C++ tests use the test session and a substitute callback. For end-to-end testing, use the separate account, install the matching web client, add a paused test torrent, compare both editors, test a duplicate, reorder rules, and verify manual choices after restarting. Test file moves only with disposable data.

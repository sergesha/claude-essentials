#!/usr/bin/env python3
"""Temporary, fail-closed patch of the pinned upstream release-please-action bundle.

Upstream action v4.4.1, commit 5c625bfb5d1ff62eadeeb3772007f7f66fdcf071,
bundling Release Please 17.3.0. See issue #202.
No changes to PR metadata; request authoritative commit-file attribution only.
Remove this script and return to the pinned upstream action after the upstream
fix is released and these regression tests pass against it.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

EXPECTED_BLOB = "fea83d05fc467e3846aeaf9d70567fb1b520a9cf"

OLD = b"""            if (mergePullRequest) {
                if (((_h = (_g = mergePullRequest.files) === null || _g === void 0 ? void 0 : _g.pageInfo) === null || _h === void 0 ? void 0 : _h.hasNextPage) &&
                    options.backfillFiles) {
                    this.logger.info(`PR #${mergePullRequest.number} has many files, backfilling`);
                    commit.files = await this.getCommitFiles(graphCommit.sha);
                }
                else {
                    // We cannot directly fetch files on commits via graphql, only provide file
                    // information for commits with associated pull requests
                    commit.files = (((_j = mergePullRequest.files) === null || _j === void 0 ? void 0 : _j.nodes) || []).map(node => node.path);
                }
            }
            else if (options.backfillFiles) {
                // In this case, there is no squashed merge commit. This could be a simple
                // merge commit, a rebase merge commit, or a direct commit to the branch.
                // Fallback to fetching the list of commits from the REST API. In the future
                // we can perhaps lazy load these.
                commit.files = await this.getCommitFiles(graphCommit.sha);
            }
"""
NEW = b"""            if (options.backfillFiles) {
                // A historical PR diff may differ from the landed commit.
                commit.files = await this.getCommitFiles(graphCommit.sha);
            }
            else if (mergePullRequest) {
                commit.files = (((_j = mergePullRequest.files) === null || _j === void 0 ? void 0 : _j.nodes) || []).map(node => node.path);
            }
"""


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def replace_attribution(data: bytes) -> bytes:
    if data.count(OLD) != 1:
        raise ValueError("Expected exactly one original Release Please attribution block")
    return data.replace(OLD, NEW, 1)


def patch_bundle(data: bytes) -> bytes:
    actual = git_blob_sha(data)
    if actual != EXPECTED_BLOB:
        raise ValueError(f"Unexpected upstream bundle: {actual}; expected {EXPECTED_BLOB}")
    return replace_attribution(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    original = args.bundle.read_bytes()
    try:
        patched = patch_bundle(original)
    except ValueError as exc:
        parser.exit(1, f"Refusing to patch: {exc}\n")
    args.bundle.write_bytes(patched)
    print(f"Verified upstream bundle {EXPECTED_BLOB}; patched blob {git_blob_sha(patched)}")


if __name__ == "__main__":
    main()

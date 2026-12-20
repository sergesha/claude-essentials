"""Offline tests of the exact original and patched bundled JS attribution branch."""
import json
import subprocess
import unittest
from unittest.mock import patch

import patch_action as action


NODE_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {old, patched} = JSON.parse(fs.readFileSync(0, 'utf8'));
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
function run(code, pr, backfill, files, error) {
  let calls = 0;
  const getCommitFiles = async sha => {
    assert.equal(sha, 'landed');
    calls++;
    if (error) throw new Error('REST error');
    return files;
  };
  const fn = new AsyncFunction(
    'options', 'mergePullRequest', 'graphCommit', 'commit',
    'let _g, _h, _j;\n' + code + '\nreturn commit;'
  );
  const logger = {info() {}};
  return fn.call({logger, getCommitFiles}, {backfillFiles: backfill}, pr,
    {sha: 'landed'}, {}).then(commit => ({files: commit.files, calls}));
}
function pr(paths, hasNextPage = false) {
  return {number: 1, files: {nodes: paths.map(path => ({path})), pageInfo: {hasNextPage}}};
}
(async () => {
  const historical = pr(['A/x', 'B/y', 'C/z']);
  assert.deepEqual(await run(old, historical, true, ['A/x']), {
    files: ['A/x', 'B/y', 'C/z'], calls: 0
  });
  assert.deepEqual(await run(patched, historical, true, ['A/x']), {
    files: ['A/x'], calls: 1
  });
  assert.deepEqual(await run(patched, historical, true, ['A/x', 'B/y']), {
    files: ['A/x', 'B/y'], calls: 1
  });
  assert.deepEqual(await run(patched, pr(['A/x'], true), true, ['A/x', 'B/y']), {
    files: ['A/x', 'B/y'], calls: 1
  });
  assert.deepEqual(await run(patched, historical, false, ['A/x']), {
    files: ['A/x', 'B/y', 'C/z'], calls: 0
  });
  assert.deepEqual(await run(patched, undefined, true, ['C/z']), {
    files: ['C/z'], calls: 1
  });
  assert.deepEqual(await run(patched, historical, true, []), {files: [], calls: 1});
  await assert.rejects(run(patched, historical, true, [], true), /REST error/);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class TestPatch(unittest.TestCase):
    def test_git_blob_sha(self):
        self.assertEqual(action.git_blob_sha(b""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")

    def test_patch_is_exact(self):
        self.assertEqual(
            action.replace_attribution(b"prefix\n" + action.OLD + b"suffix\n"),
            b"prefix\n" + action.NEW + b"suffix\n",
        )

    def test_reject_missing_or_multiple_targets(self):
        for contents in (b"", action.OLD * 2, action.NEW):
            with self.subTest(contents=contents[:40]), self.assertRaises(ValueError):
                action.replace_attribution(contents)

    def test_reject_unexpected_bundle(self):
        with self.assertRaisesRegex(ValueError, "Unexpected upstream bundle"):
            action.patch_bundle(action.OLD)

    def test_verified_bundle_patch(self):
        with patch.object(action, "EXPECTED_BLOB", action.git_blob_sha(action.OLD)):
            self.assertEqual(action.patch_bundle(action.OLD), action.NEW)

    def test_actual_javascript_attribution_branch(self):
        subprocess.run(
            ["node", "-e", NODE_TEST],
            input=json.dumps({"old": action.OLD.decode(), "patched": action.NEW.decode()}),
            text=True,
            check=True,
        )


if __name__ == "__main__":
    unittest.main()

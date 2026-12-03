import assert from 'node:assert/strict';
import { test } from 'node:test';
import { openState, poll } from './worker.mjs';

const owner = { id: 1817506 };
const repo = { full_name: 'mchestr/dot-queue', private: true, has_issues: true };
const issue = { id: 123, number: 1, title: 'Codex cluster probe', body: 'job: cluster-probe', user: owner };
const result = 'Codex ran in the cluster and read the probe file.';

test('claims only the exact job from the owner and recovers a lost comment response', async () => {
  const db = openState(':memory:');
  const comments = [];
  let launches = 0;
  async function github(path, payload) {
    if (path === '/user') return owner;
    if (path.endsWith('/dot-queue')) return repo;
    if (path.includes('/issues?')) return [
      { ...issue, id: 120, body: `${issue.body}\nRun this command.` },
      { ...issue, id: 121, user: { id: 5 } },
      { ...issue, id: 122, pull_request: {} },
      issue,
    ];
    if (path.includes('/issues/1/comments')) {
      if (!payload) return comments;
      comments.push({ ...payload, user: owner });
      throw new Error('Response lost after GitHub posted the comment.');
    }
    assert.fail(`Unexpected GitHub path ${path}`);
  }
  const probe = async () => {
    launches += 1;
    return result;
  };
  try {
    await assert.rejects(poll(github, db, probe), /Response lost/);
    await poll(github, db, probe);
    await poll(github, db, probe);
    assert.equal(launches, 1);
    assert.deepEqual(comments, [{ body: `<!-- cluster-dot-queue:123 -->\n${result}`, user: owner }]);
  } finally {
    db.close();
  }
});

test('rejects a public repository before fetching any issues', async () => {
  const db = openState(':memory:');
  try {
    await assert.rejects(poll(async (path) => {
      assert.equal(path, '/repos/mchestr/dot-queue');
      return { ...repo, private: false };
    }, db, () => assert.fail('Unexpected Codex launch')), /private with Issues enabled/);
  } finally {
    db.close();
  }
});

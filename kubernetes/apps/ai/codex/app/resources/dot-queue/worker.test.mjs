import assert from 'node:assert/strict';
import { test } from 'node:test';
import { openState, poll } from './worker.mjs';
import { formatClusterHealth } from './cluster-health.mjs';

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
    await assert.rejects(poll(github, db, { probe }), /Response lost/);
    await poll(github, db, { probe });
    await poll(github, db, { probe });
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
    }, db, { probe: () => assert.fail('Unexpected Codex launch') }), /private with Issues enabled/);
  } finally {
    db.close();
  }
});

test('runs the health job from its exact queue request', async () => {
  const db = openState(':memory:');
  const healthIssue = { ...issue, id: 124, number: 2, title: 'Kubernetes cluster health', body: 'job: cluster-health' };
  const receipt = '### Kubernetes health check for `home`\n\n- Nodes Ready: 3/3';
  const posted = [];
  async function github(path, payload) {
    if (path === '/user') return owner;
    if (path.endsWith('/dot-queue')) return repo;
    if (path.includes('/issues?')) return [
      { ...healthIssue, id: 125, body: 'job: cluster-health\nextra input' },
      healthIssue,
    ];
    assert.match(path, /\/issues\/2\/comments/);
    if (!payload) return posted;
    posted.push(payload);
  }
  try {
    await poll(github, db, { health: async () => receipt });
    assert.deepEqual(posted, [{ body: `<!-- cluster-dot-queue:124 -->\n${receipt}` }]);
  } finally {
    db.close();
  }
});

test('counts node readiness and separates unhealthy, completed, and terminating pods', () => {
  const conditions = status => [{ type: 'Ready', status }];
  const node = (name, ready) => ({ metadata: { name }, status: { conditions: conditions(ready) } });
  const pod = (name, phase, ready) => ({
    metadata: { name, namespace: 'apps' }, status: { phase, conditions: conditions(ready) },
  });
  const crash = pod('crash', 'Running', 'False');
  crash.status.containerStatuses = [{ state: { waiting: { reason: 'CrashLoopBackOff' } } }];
  const terminating = pod('terminating', 'Running', 'False');
  terminating.metadata.deletionTimestamp = '2026-12-03T17:00:00Z';
  const report = formatClusterHealth([node('m0', 'True'), node('m1', 'Unknown')], [
    pod('ready', 'Running', 'True'), pod('job', 'Succeeded', 'False'),
    pod('pending', 'Pending', 'False'), crash, terminating,
  ], new Date('2026-12-03T17:00:00Z'));
  assert.match(report, /Nodes Ready: 1\/2/);
  assert.match(report, /NotReady nodes: 1 \(m1\)/);
  assert.match(report, /Pods Running and Ready: 1/);
  assert.match(report, /Unhealthy pods: 2/);
  assert.match(report, /Terminating pods: 1/);
  assert.match(report, /Completed pods: 1/);
  assert.match(report, /`apps\/pending` · Pending/);
  assert.match(report, /`apps\/crash` · CrashLoopBackOff/);
});

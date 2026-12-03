import { randomBytes } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { basename, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { setTimeout } from 'node:timers/promises';
import { codexSocket, runProbe } from './codex-probe.mjs';
import { checkClusterHealth } from './cluster-health.mjs';

const repo = 'mchestr/dot-queue';
const authorId = 1817506;
const success = 'Codex ran in the cluster and read the probe file.';

export function openState(path) {
  const db = new DatabaseSync(path);
  db.exec(`
    CREATE TABLE IF NOT EXISTS jobs (
      issue_id INTEGER PRIMARY KEY,
      issue_number INTEGER NOT NULL,
      claimed_at INTEGER NOT NULL DEFAULT (unixepoch()),
      result TEXT,
      posted INTEGER NOT NULL DEFAULT 0
    ) STRICT;
  `);
  return db;
}

async function* pages(github, path) {
  const separator = path.includes('?') ? '&' : '?';
  for (let page = 1; ; page += 1) {
    const items = await github(`${path}${separator}per_page=100&page=${page}`);
    yield* items;
    if (items.length < 100) return;
  }
}

export async function poll(github, db, { probe, health }) {
  const jobs = new Map([
    ['job: cluster-probe', {
      title: 'Codex cluster probe',
      run: probe,
      failure: 'The cluster worker could not verify the Codex probe.',
    }],
    ['job: cluster-health', {
      title: 'Kubernetes cluster health',
      run: health,
      failure: 'The cluster worker could not read node and pod health.',
    }],
  ]);
  const base = `/repos/${repo}`;
  const metadata = await github(base);
  if (metadata.full_name !== repo || metadata.private !== true || metadata.has_issues !== true) {
    throw new Error('The queue requires mchestr/dot-queue to be private with Issues enabled.');
  }
  const worker = await github('/user');
  db.prepare(`UPDATE jobs SET result = 'The worker stopped before it saved a result.'
    WHERE result IS NULL AND claimed_at < unixepoch() - 180`).run();

  const claim = db.prepare('INSERT OR IGNORE INTO jobs (issue_id, issue_number) VALUES (?, ?)');
  const store = db.prepare('UPDATE jobs SET result = ? WHERE issue_id = ?');
  for await (const issue of pages(github, `${base}/issues?state=open&sort=created&direction=asc`)) {
    const job = jobs.get(issue.body?.trim());
    if (issue.pull_request || issue.user?.id !== authorId || !Number.isSafeInteger(issue.id)
        || !Number.isSafeInteger(issue.number) || !job?.run || issue.title !== job.title) continue;
    if (!claim.run(issue.id, issue.number).changes) continue;

    let result;
    try {
      result = await job.run();
    } catch (error) {
      console.error(`Queue job failed for issue ${issue.number}. ${error.message}`);
      result = job.failure;
    }
    store.run(result, issue.id);
  }

  const markPosted = db.prepare('UPDATE jobs SET posted = 1 WHERE issue_id = ?');
  for (const job of db.prepare('SELECT * FROM jobs WHERE result IS NOT NULL AND posted = 0').all()) {
    const path = `${base}/issues/${job.issue_number}/comments`;
    const marker = `<!-- cluster-dot-queue:${job.issue_id} -->`;
    let posted = false;
    for await (const comment of pages(github, path)) {
      if (comment.user?.id !== worker.id || !comment.body?.startsWith(marker)) continue;
      posted = true;
      break;
    }
    if (!posted) await github(path, { body: `${marker}\n${job.result}` });
    markPosted.run(job.issue_id);
  }
}

function githubClient(token) {
  return async (path, payload) => {
    const response = await fetch(`https://api.github.com${path}`, {
      method: payload ? 'POST' : 'GET',
      body: payload ? JSON.stringify(payload) : undefined,
      headers: {
        Accept: 'application/vnd.github+json',
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        'X-GitHub-Api-Version': '2022-11-28',
      },
      redirect: 'error',
      signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) throw new Error(`GitHub returned HTTP ${response.status} for ${path}.`);
    return response.json();
  };
}

async function main() {
  const marker = process.env.DOT_QUEUE_PROBE_FILE ?? fileURLToPath(new URL('../dot-cluster-probe.txt', import.meta.url));
  const mode = process.argv[2];
  if (mode === '--check-health') {
    console.log(await checkClusterHealth());
    return;
  }
  if (mode === '--check') {
    const result = await runProbe(marker);
    console.log(result);
    if (result !== success) process.exitCode = 1;
    return;
  }

  const token = process.env.DOT_QUEUE_GITHUB_TOKEN;
  const tokenFile = process.env.DOT_QUEUE_GITHUB_TOKEN_FILE;
  const path = process.env.DOT_QUEUE_STATE;
  if ((!token && !tokenFile) || !path) throw new Error('Set the GitHub token source and DOT_QUEUE_STATE.');
  await mkdir(dirname(path), { recursive: true, mode: 0o700 });
  if (process.env.DOT_QUEUE_PROBE_FILE) {
    try {
      await writeFile(marker, `dot-cluster-${randomBytes(12).toString('hex')}\n`, { flag: 'wx', mode: 0o600 });
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
  }
  const db = openState(path);
  try {
    do {
      try {
        const github = githubClient(token ?? (await readFile(tokenFile, 'utf8')).trim());
        const socket = await codexSocket().catch(() => null);
        await poll(github, db, { probe: socket ? () => runProbe(marker) : undefined, health: checkClusterHealth });
      } catch (error) {
        if (mode === '--once') throw error;
        console.error(error.message);
      }
      if (mode !== '--once') await setTimeout(30_000);
    } while (mode !== '--once');
  } finally {
    db.close();
  }
}

if (basename(process.argv[1] ?? '') === 'worker.mjs') {
  main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}

import { readFile } from 'node:fs/promises';
import { get } from 'node:https';

const serviceAccount = '/var/run/secrets/kubernetes.io/serviceaccount';
const kubernetes = 'https://kubernetes.default.svc';

function readPage(url, options) {
  return new Promise((resolve, reject) => {
    get(url, options, async response => {
      try {
        if (response.statusCode !== 200) {
          response.resume();
          throw new Error(`Kubernetes returned HTTP ${response.statusCode} for ${url.pathname}.`);
        }
        response.setEncoding('utf8');
        let body = '';
        for await (const chunk of response) body += chunk;
        resolve(JSON.parse(body));
      } catch (error) {
        reject(error);
      }
    }).on('error', reject);
  });
}

async function listResources(resource, options) {
  const url = new URL(`/api/v1/${resource}`, kubernetes);
  url.searchParams.set('limit', '100');
  const resources = [];
  let next;
  do {
    if (next) url.searchParams.set('continue', next);
    const page = await readPage(url, options);
    resources.push(...page.items);
    next = page.metadata.continue;
  } while (next);
  return resources;
}

function isReady(resource) {
  return resource.status?.conditions?.some(condition => condition.type === 'Ready' && condition.status === 'True');
}

function podStatus(pod) {
  const status = pod.status ?? {};
  const containers = [...(status.initContainerStatuses ?? []), ...(status.containerStatuses ?? [])];
  const reason = containers.map(container => container.state?.waiting?.reason).find(Boolean);
  if (reason && /^[A-Za-z][A-Za-z0-9]{0,39}$/.test(reason)) return reason;
  return status.phase === 'Running' ? 'NotReady' : (status.phase ?? 'Unknown');
}

export function formatClusterHealth(nodes, pods, checkedAt) {
  const notReady = nodes.filter(node => !isReady(node));
  const completed = pods.filter(pod => pod.status?.phase === 'Succeeded');
  const live = pods.filter(pod => pod.status?.phase !== 'Succeeded');
  const terminating = live.filter(pod => pod.metadata.deletionTimestamp);
  const active = live.filter(pod => !pod.metadata.deletionTimestamp);
  const unhealthy = active.filter(pod => pod.status?.phase !== 'Running' || !isReady(pod));

  const lines = [
    '### Kubernetes health check for `home`',
    '',
    `Checked at ${checkedAt.toISOString()}.`,
    '',
    `- Nodes Ready: ${nodes.length - notReady.length}/${nodes.length}`,
    `- NotReady nodes: ${notReady.length}${notReady.length ? ` (${notReady.map(node => node.metadata.name).join(', ')})` : ''}`,
    `- Pods Running and Ready: ${active.length - unhealthy.length}`,
    `- Unhealthy pods: ${unhealthy.length}`,
    `- Terminating pods: ${terminating.length}`,
    `- Completed pods: ${completed.length}`,
  ];
  if (unhealthy.length) lines.push('', 'Unhealthy pod details', '');
  for (const pod of unhealthy.slice(0, 100)) {
    lines.push(`- \`${pod.metadata.namespace}/${pod.metadata.name}\` · ${podStatus(pod)}`);
  }
  if (unhealthy.length > 100) lines.push(`- ${unhealthy.length - 100} more unhealthy pods.`);
  return lines.join('\n');
}

export async function checkClusterHealth() {
  const [ca, token] = await Promise.all([
    readFile(`${serviceAccount}/ca.crt`),
    readFile(`${serviceAccount}/token`, 'utf8'),
  ]);
  const options = {
    ca,
    headers: { Authorization: `Bearer ${token.trim()}`, Accept: 'application/json' },
    signal: AbortSignal.timeout(30_000),
  };
  const [nodes, pods] = await Promise.all([listResources('nodes', options), listResources('pods', options)]);
  return formatClusterHealth(nodes, pods, new Date());
}

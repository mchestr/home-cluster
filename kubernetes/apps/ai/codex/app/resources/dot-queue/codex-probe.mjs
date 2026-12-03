import { once, on } from 'node:events';
import { readFile } from 'node:fs/promises';
import { resolve, dirname } from 'node:path';
import WebSocket from 'ws';

export async function codexSocket() {
  if (process.env.DOT_QUEUE_CODEX_SOCKET) return process.env.DOT_QUEUE_CODEX_SOCKET;

  const sockets = await readFile('/proc/net/unix', 'utf8');
  const listeners = sockets.split('\n').map(line => line.trim().split(/\s+/)).filter(fields => (
    fields[3] === '00010000' && fields[4] === '0001' && fields[5] === '01'
    && fields[7]?.startsWith('/tmp/codex-daemon-')
  ));
  if (listeners.length !== 1) throw new Error('Expected one listening Codex Unix socket.');
  return listeners[0][7];
}

export async function runProbe(markerPath) {
  const path = resolve(markerPath);
  const marker = (await readFile(path, 'utf8')).trim();
  if (!/^dot-cluster-[a-f0-9]{24}$/.test(marker)) throw new Error('Invalid probe file.');

  const signal = AbortSignal.timeout(90_000);
  const socket = new WebSocket(`ws+unix://${await codexSocket()}:/`, { handshakeTimeout: 5_000 });
  const messages = on(socket, 'message', { signal, close: ['close'] });
  let requestId = 0;
  let activeThread;
  let activeTurn;

  function send(message) {
    socket.send(JSON.stringify(message));
  }

  async function nextMessage() {
    const event = await messages.next();
    if (event.done) throw new Error('Codex closed the connection.');
    return JSON.parse(event.value[0]);
  }

  async function call(method, params) {
    const id = ++requestId;
    send({ id, method, params });
    while (true) {
      const message = await nextMessage();
      if (message.id !== id || message.method) continue;
      if (message.error) throw new Error(`Codex rejected ${method} (${message.error.code}).`);
      return message.result;
    }
  }

  try {
    await once(socket, 'open', { signal });
    await call('initialize', {
      clientInfo: { name: 'cluster_dot_queue', version: '0.1.0' },
      capabilities: { experimentalApi: true },
    });
    send({ method: 'initialized' });

    const { thread } = await call('thread/start', { cwd: dirname(path), ephemeral: true });
    if (!thread.ephemeral) throw new Error('Codex did not confirm a temporary thread.');
    activeThread = thread.id;
    const { turn } = await call('turn/start', {
      threadId: thread.id,
      input: [{ type: 'text', text: [
        `Read the single line in ${JSON.stringify(path)} with cat and return the line exactly.`,
        'Read only that file. Do not write files, call MCP tools, or start other tasks.',
      ].join(' ') }],
    });
    activeTurn = turn.id;

    let matched = false;
    while (true) {
      const { method, params, id } = await nextMessage();
      if (params?.threadId !== activeThread) continue;
      if (id !== undefined && method) return 'Codex requested approval. The probe stopped.';
      if (method === 'item/completed' && params.item.type === 'agentMessage') {
        matched = params.item.text.trim() === marker;
      }
      if (method === 'turn/completed' && params.turn.id === activeTurn) {
        activeTurn = undefined;
        if (params.turn.status !== 'completed' || !matched) {
          throw new Error('Codex did not return the expected probe value.');
        }
        return 'Codex ran in the cluster and read the probe file.';
      }
    }
  } finally {
    if (activeTurn && socket.readyState === WebSocket.OPEN) {
      send({ id: ++requestId, method: 'turn/interrupt', params: { threadId: activeThread, turnId: activeTurn } });
    }
    socket.close();
    await messages.return();
  }
}

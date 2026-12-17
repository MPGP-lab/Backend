import { createServer } from 'node:http';
import { Worker, workerData, isMainThread, parentPort } from 'node:worker_threads';
import { pathToFileURL } from 'node:url';
import { solve, validate } from './solver.mjs';

function run(input) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL(import.meta.url), { workerData: input });
    worker.once('message', resolve);
    worker.once('error', reject);
    worker.once('exit', () => reject(new Error('worker exited before responding')));
  });
}

export function makeServer(limit = 4) {
  let active = 0;
  return createServer({ requestTimeout: 15000 }, async (req, res) => {
    const send = (status, data) => {
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify(data));
    };
    if (req.method === 'GET' && req.url === '/health')
      return send(200, { active, limit });
    if (req.method !== 'POST' || req.url !== '/plan')
      return send(404, { error: 'Use POST /plan or GET /health' });
    if (req.headers['content-type']?.split(';')[0].trim().toLowerCase() !== 'application/json')
      return send(415, { error: 'Expected application/json' });

    let input;
    try {
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        if (size > 32768) return send(413, { error: 'Body exceeds 32 KiB' });
        chunks.push(chunk);
      }
      input = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      validate(input);
    } catch (error) {
      return send(400, { error: error instanceof RangeError ? error.message : 'Invalid JSON' });
    }
    if (active >= limit) return send(503, { error: 'All workers busy' });
    active++;
    try {
      const plan = await run(input);
      send(plan.feasible ? 200 : 422, plan);
    } catch {
      send(500, { error: 'Computation failed' });
    } finally {
      active--;
    }
  });
}

if (!isMainThread) {
  parentPort.postMessage(solve(workerData));
} else if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  makeServer().listen(8081, '127.0.0.1', () => console.log('http://127.0.0.1:8081/health'));
}

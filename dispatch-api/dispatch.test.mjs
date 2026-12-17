import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { solve } from './solver.mjs';
import { makeServer } from './server.mjs';

const sample = JSON.parse(readFileSync(new URL('./example.json', import.meta.url)));

test('closest stop first would miss B', () => {
  const plan = solve(sample);
  assert.deepEqual(plan.route.map(s => s.id), ['B','A','C']);
  assert.deepEqual(plan.route.map(s => s.wait), [0,7,6]);
  assert.equal(plan.returnAt, 616);
});

test('return deadline inclusive', () => {
  assert.equal(solve({...sample, deadline:616}).feasible, true);
  assert.equal(solve({...sample, deadline:615}).feasible, false);
});

test('unreachable depot', () => {
  const blocked = structuredClone(sample);
  for (const row of blocked.travel.slice(1)) row[0] = null;
  assert.equal(solve(blocked).feasible, false);
});

test('invalid data rejected', () => {
  for (const patch of [{travel:[]}, {stops:[]}, {start:-1},
      {stops:[sample.stops[0], sample.stops[0]]}, {stops:Array(15).fill(null)}])
    assert.throws(() => solve({...sample, ...patch}), RangeError);
});

// Independent oracle. Enumerate permutations without caching subset states.
function brute({stops, travel, start, deadline}) {
  let best = Infinity;
  function visit(from, time, remaining) {
    if (!remaining.length) {
      const back = travel[from][0];
      if (back !== null && time + back <= deadline) best = Math.min(best, time + back);
      return;
    }
    for (const next of remaining) {
      const leg = travel[from][next];
      if (leg === null) continue;
      const s = stops[next-1];
      const end = Math.max(s.open, time + leg) + s.service;
      if (end <= s.close) visit(next, end, remaining.filter(x => x !== next));
    }
  }
  visit(0, start, stops.map((_, i) => i+1));
  return best;
}

test('120 reproducible instances against exhaustive enumeration', () => {
  let seed = 43;
  const rand = n => {
    seed = (Math.imul(seed,1664525) + 1013904223) >>> 0;
    return Math.floor(seed / 2**32 * n);
  };
  let feasible = 0;
  for (let k=0; k<120; k++) {
    const n = 1 + k % 7;
    const stops = Array.from({length:n}, (_,i) => ({
      id:String(i+1), open:rand(30), close:30+rand(90), service:rand(8)
    }));
    const travel = Array.from({length:n+1}, (_,i) =>
      Array.from({length:n+1}, (_,j) => i===j ? 0 : rand(8) ? rand(20) : null));
    const input = {start:0, deadline:50+rand(100), travel, stops};
    const plan = solve(input);
    assert.equal(plan.returnAt ?? Infinity, brute(input), 'case ' + k);
    if (!plan.feasible) continue;
    feasible++;
    assert.equal(new Set(plan.route.map(s => s.id)).size, n);
    let time = 0, last = 0;
    for (const step of plan.route) {
      const next = Number(step.id);
      const stop = stops[next-1];
      assert.notEqual(travel[last][next], null);
      assert.equal(step.arrival, time + travel[last][next]);
      assert.equal(step.end, Math.max(step.arrival, stop.open) + stop.service);
      assert.ok(step.end <= stop.close);
      time = step.end;
      last = next;
    }
    assert.equal(plan.returnAt, time + travel[last][0]);
  }
  assert.ok(feasible > 0 && feasible < 120);
});

test('14 stops at maximum size', () => {
  const stops = Array.from({length:14}, (_,i) =>
    ({id:String(i), open:0, close:100, service:1}));
  const travel = Array.from({length:15}, (_,i) =>
    Array.from({length:15}, (_,j) => Number(i !== j)));
  assert.equal(solve({start:0,deadline:100,stops,travel}).duration,29);
});

async function listen(t, limit) {
  const server = makeServer(limit);
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const base = 'http://127.0.0.1:' + server.address().port;
  return (body, type='application/json') => fetch(base+'/plan', {
    method:'POST', headers:{'content-type':type}, body
  });
}

test('HTTP contract with real worker thread', async t => {
  const post = await listen(t);
  const response = await post(JSON.stringify(sample));
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), solve(sample));
  assert.equal((await post(JSON.stringify({...sample, deadline:550}))).status,422);
  assert.equal((await post('{')).status,400);
  assert.equal((await post('{}','text/plain')).status,415);
  assert.equal((await post('x'.repeat(33000))).status,413);
});

test('backpressure', async t => {
  const post = await listen(t,0);
  assert.equal((await post(JSON.stringify(sample))).status,503);
});

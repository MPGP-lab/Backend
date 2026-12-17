// Times are integer minutes. Matrix index zero is the depot.
export function validate(input) {
  const { stops, travel, start, deadline } = input ?? {};
  const time = x => Number.isInteger(x) && x >= 0 && x <= 10080;
  if (!time(start) || !time(deadline) || start > deadline)
    throw new RangeError('Expected 0 <= start <= deadline <= 10080');
  if (!Array.isArray(stops) || stops.length < 1 || stops.length > 14)
    throw new RangeError('Expected 1..14 stops');
  const ids = new Set();
  for (const stop of stops) {
    const { id, open, close, service } = stop ?? {};
    if (typeof id !== 'string' || !id.trim() || id.length > 64 || ids.has(id))
      throw new RangeError('Expected distinct stop IDs of 1..64 characters');
    ids.add(id);
    if (![open, close, service].every(time) || open > close)
      throw new RangeError('Invalid window or service duration');
  }
  const size = stops.length + 1;
  if (!Array.isArray(travel) || travel.length !== size ||
      !travel.every((row, i) => Array.isArray(row) && row.length === size &&
        row[i] === 0 && row.every(t => time(t) || t === null)))
    throw new RangeError('Expected a square travel matrix with zero diagonal');
}

export function solve(input) {
  validate(input);
  const { stops, travel, start, deadline } = input;
  const n = stops.length;
  const full = (1 << n) - 1;
  const width = n + 1;
  const finish = new Float64Array((full + 1) * width).fill(Infinity);
  const parent = new Int8Array(finish.length).fill(-1);
  finish[0] = start;

  // For a fixed subset and endpoint, an earlier finish dominates:
  // waiting is allowed, so it can reproduce any later continuation.
  for (let mask = 0; mask < full; mask++) {
    for (let last = 0; last <= n; last++) {
      const current = finish[mask * width + last];
      if (!Number.isFinite(current)) continue;
      for (let i = 0; i < n; i++) {
        const bit = 1 << i;
        const drive = travel[last][i + 1];
        if ((mask & bit) || drive === null) continue;
        const stop = stops[i];
        const end = Math.max(current + drive, stop.open) + stop.service;
        const slot = (mask | bit) * width + i + 1;
        if (end <= stop.close && end <= deadline && end < finish[slot]) {
          finish[slot] = end;
          parent[slot] = last;
        }
      }
    }
  }

  let returnAt = Infinity;
  let last = -1;
  for (let j = 1; j <= n; j++) {
    const back = travel[j][0];
    if (back === null) continue;
    const end = finish[full * width + j] + back;
    if (end <= deadline && end < returnAt) {
      returnAt = end;
      last = j;
    }
  }
  if (last < 0) return { feasible: false };

  const route = [];
  const returnDrive = travel[last][0];
  let mask = full;
  while (mask) {
    const slot = mask * width + last;
    const prev = parent[slot];
    const stop = stops[last - 1];
    mask ^= 1 << (last - 1);
    const drive = travel[prev][last];
    const arrival = finish[mask * width + prev] + drive;
    const begin = Math.max(arrival, stop.open);
    route.push({ id: stop.id, drive, arrival, wait: begin - arrival, begin, end: finish[slot] });
    last = prev;
  }
  route.reverse();
  return { feasible: true, route, returnDrive, returnAt, duration: returnAt - start };
}

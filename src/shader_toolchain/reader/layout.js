"use strict";

// Reconstruct the register changes from the token stream. The exported claim
// supplies only the expected counts and kind. It never tells this checker
// which word to read, where a value was defined, or which lanes to pair.
function checkShaderLayout(left, right, programs, claim) {
  const x = programs.a.body, y = programs.b.body;
  function check(condition, message) {
    if (!condition) throw new Error("DXBC layout · " + message);
  }
  function same(a, b) {
    return a.length === b.length && a.every((v, i) => v === b[i]);
  }
  function finish(summary, edits) {
    check(Object.keys(summary).length === Object.keys(claim).length &&
      Object.entries(summary).every(([k, v]) => JSON.stringify(v) === JSON.stringify(claim[k])),
      "different layout summary");
    return {summary, edits};
  }
  function destCount(op) {
    if (/^(imul|umul|udiv|sincos|swapc)$/.test(op.name)) return 2;
    if (!op.args.length || /^(if|breakc|continuec|retc|discard|store_.+|atomic_.+)$/.test(op.name)) return 0;
    return 1;
  }
  if (claim.kind === "self-copy") {
    check(x.length && y.length === x.length + 1 && left.program === right.program, "instruction count");
    const i = x.findIndex((op, j) => !same(op.words, y[j].words));
    check(i > 0, "missing copy or reaching value");
    const op = y[i], start = 4 * op.offset;
    check(op.name === "mov" && op.words.length === 5 && !op.flags, "expected plain MOV");
    const [dst, src] = op.args;
    check(dst.bank === "r" && dst.slot === src.slot && dst.mask && !src.mask &&
      dst.lanes.length === 1 && same(dst.lanes, src.lanes) &&
      op.args.every(a => !a.relative && !a.modifier && !a.precision), "not an identity copy");
    const lane = dst.lanes[0];
    // Trace the copied component to a preceding definition in this block.
    const writer = y.slice(0, i).findLastIndex(step => {
      check(!/^(if|else|endif|loop|endloop|break|continue|ret)$/.test(step.name), "control flow before copy");
      return step.args.slice(0, destCount(step)).some(d => d.slot === dst.slot && d.lanes.includes(lane));
    });
    check(writer >= 0, "no definition before copy");
    check(same(left.code.subarray(0, 4), right.code.subarray(0, 4)) &&
      same(left.code.subarray(8, start), right.code.subarray(8, start)) &&
      same(left.code.subarray(start), right.code.subarray(start + 20)), "additional program changes");
    const [a, b] = [left, right].map(side => {
      const bytes = side.chunks.get("STAT");
      check(bytes?.length === 148, "missing SM5 statistics");
      return new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    });
    for (let j = 0; j < 37; ++j) {
      const extra = Number(j === 0 || j === 19);
      check(a.getUint32(4 * j, true) + extra === b.getUint32(4 * j, true), "unexpected STAT change");
    }
    const component = dst.slot + "." + "xyzw"[lane];
    return finish({kind: claim.kind, rebuilt: op.offset, component},
      [{rebuilt: op.offset, name: "mov", reads: [component], writes: [component], producer: y[writer].offset}]);
  }
  check(x.length && x.length === y.length && left.program === right.program &&
    same(left.code.subarray(0, 4 * x[0].offset), right.code.subarray(0, 4 * y[0].offset)),
    "different declarations or instruction count");
  const changed = x.flatMap((op, i) => same(op.words, y[i].words) ? [] : [i]);
  check(changed.length, "no instruction changes");

  if (claim.kind === "move") {
    const low = changed[0], high = changed.at(-1);
    // Verify a rotation of complete instructions. Try both directions,
    // including the ambiguous case of a MOV and one neighboring operation.
    for (const [from, to] of [[low, high], [high, low]]) {
      const direction = Math.sign(to - from);
      if (!direction || x[from].name !== "mov" || !same(x[from].words, y[to].words)) continue;
      function access(op) {
        const n = destCount(op);
        check(n && !/^(sample|ld|gather|deriv)/.test(op.name), "non-ALU instruction");
        const reads = new Set(), writes = new Set();
        op.args.forEach((arg, i) => {
          check(!arg.relative && ["r", "v", "o", "cb", "literal"].includes(arg.bank), "indirect operand");
          if (arg.bank === "r" || arg.bank === "o") {
            for (const lane of arg.lanes) (i < n ? writes : reads).add(arg.slot + "." + "xyzw"[lane]);
          }
        });
        return {reads, writes};
      }
      const moved = access(x[from]);
      let match = true;
      for (let i = from; i !== to; i += direction) {
        if (!same(x[i + direction].words, y[i].words)) {
          match = false;
          break;
        }
        const {reads, writes} = access(x[i + direction]);
        for (const lane of moved.writes) check(!reads.has(lane) && !writes.has(lane), "MOV destination hazard");
        for (const lane of moved.reads) check(!writes.has(lane), "MOV source overwritten");
      }
      if (!match) continue;
      const original = x[from].offset, rebuilt = y[to].offset;
      return finish({kind: "move", original, rebuilt, crossed: high - low},
        [{original, rebuilt, name: "mov", reads: [...moved.reads], writes: [...moved.writes]}]);
    }
    check(false, "instructions are not an independent MOV relocation");
  }

  check(claim.kind === "temporary-lanes", "unknown explanation");
  function lane(arg, i) {
    check(!arg.mask && [1, 4].includes(arg.lanes.length), "invalid source");
    return arg.lanes[arg.lanes.length === 1 ? 0 : i];
  }
  // One key records a pair of components, e.g. r2.xz means original r2.x
  // is held in r2.z in the rebuilt shader.
  const key = (arg, i, j) => arg.slot + "." + "xyzw"[i] + "xyzw"[j];
  const before = pair => pair.slice(0, -1), after = pair => pair.slice(0, -2) + pair.at(-1);
  function step(a, b) {
    check(a.offset === b.offset && a.words[0] === b.words[0] && a.mode === b.mode &&
      !/^(sync|store_|atomic_)/.test(a.name), "different instructions or unsupported effects");
    const needs = new Set(), writes = new Set();
    function read(p, q, i, j) {
      const u = lane(p, i), v = lane(q, j);
      if (p.bank === "r") needs.add(key(p, u, v));
      else if (p.bank === "literal") check(p.bits[u] === q.bits[v], "literal changed");
      else check(u === v, "different external component");
    }
    const n = destCount(a);
    a.args.forEach((arg, i) => {
      const l = a.operands[i], r = b.operands[i], other = b.args[i];
      check(!["x", "g", "u"].includes(arg.bank), "indexed or mutable register file");
      const mask = arg.bits.length || (l[0] & 3) !== 2 ? 0 : [0xf0, 0xff0, 0x30][(l[0] >> 2) & 3];
      const end = l.length - arg.bits.length;
      check(!((l[0] ^ r[0]) & ~mask) && l.length === r.length &&
        same(l.subarray(1, end), r.subarray(1, end)) &&
        same([...arg.bits].sort(), [...other.bits].sort()) && arg.lanes.length === other.lanes.length,
        "changed operand at DWORD " + a.offset);
      if (arg.relative) read(arg.relative, other.relative, 0, 0);
      if (i < n && arg.bank !== "r") check(same(l, r), "external destination");
    });
    if (!n && a.args.length) read(a.args[0], b.args[0], 0, 0);
    for (let d = 0; d < n; ++d) {
      const dest = a.args[d], other = b.args[d];
      if (dest.bank === "null") continue;
      let pairs = dest.lanes.map((v, i) => [v, other.lanes[i]]);
      if (/^(sample|ld|gather)/.test(a.name)) {
        const t = a.args.findIndex(arg => arg.bank === "t");
        check(t >= 0, "texture binding");
        const free = other.lanes.slice();
        pairs = dest.lanes.map(i => {
          const index = free.findIndex(j => lane(b.args[t], j) === lane(a.args[t], i));
          check(index >= 0, "texture result channel");
          const j = free.splice(index, 1)[0];
          check(dest.bank === "r" || i === j, "external texture result");
          return [i, j];
        });
        for (let p = n; p < a.args.length; ++p) {
          if (p === t) continue;
          const l = a.args[p], r = b.args[p];
          if (l.bank === "s") check(same(l.lanes, r.lanes), "sampler component");
          else l.lanes.forEach((_, i) => read(l, r, i, i));
        }
      } else {
        const inputs = a.name.startsWith("dp") ? Array.from({length: +a.name[2]}, (_, i) => [i, i]) : pairs;
        for (let p = n; p < a.args.length; ++p) {
          for (const [i, j] of inputs) read(a.args[p], b.args[p], i, j);
        }
      }
      if (dest.bank === "r") {
        for (const [i, j] of pairs) {
          check(i === j || !(a.flags & 0x780000), "precise component");
          writes.add(key(dest, i, j));
        }
      }
    }
    return {needs, writes};
  }

  const steps = x.map((op, i) => step(op, y[i])), registers = new Set();
  function different(set) {
    const result = [];
    for (const pair of set) {
      if (before(pair) === after(pair)) continue;
      registers.add(pair.slice(0, -3));
      result.push([before(pair), after(pair)]);
    }
    return result;
  }
  const edits = changed.map(i => {
    const reads = different(steps[i].needs), writes = different(steps[i].writes);
    check(reads.length || writes.length, "unexplained token difference");
    return {original: x[i].offset, rebuilt: y[i].offset, name: x[i].name, reads, writes};
  });

  // Check in reverse. Each required pair must have a matching producer
  // along every path. A write to only one side invalidates that link.
  const successors = x.map(() => []), choices = [], loops = [];
  function edge(from, to) { successors[from].push(to); }
  x.forEach(({name}, i) => {
    if (!["else", "endloop", "break", "continue", "ret"].includes(name)) edge(i, i + 1);
    switch (name) {
      case "if": choices.push(i); break;
      case "else": edge(choices.pop(), i + 1); choices.push(i); break;
      case "endif": edge(choices.pop(), i + 1); break;
      case "loop": loops.push({start: i + 1, exits: []}); break;
      case "continue": case "continuec": edge(i, loops.at(-1).start); break;
      case "break": case "breakc": loops.at(-1).exits.push(i); break;
      case "endloop": {
        const loop = loops.pop();
        edge(i, loop.start);
        for (const j of loop.exits) edge(j, i + 1);
        break;
      }
    }
  });
  // A return or unconditional break can leave dead instructions just
  // before a join. Only propagate needs along paths from the entry.
  const predecessors = x.map(() => []), reachable = new Set([0]);
  for (const i of reachable) {
    for (const j of successors[i]) {
      predecessors[j].push(i);
      reachable.add(j);
    }
  }
  const pending = [...reachable];
  while (pending.length) {
    const i = pending.pop();
    check(i || !steps[i].needs.size, "uninitialized temporary on entry");
    for (const prev of predecessors[i]) {
      const {needs, writes} = steps[prev];
      let added = false;
      for (const pair of steps[i].needs) {
        if (writes.has(pair)) continue;
        for (const def of writes) {
          check(before(def) !== before(pair) && after(def) !== after(pair),
            "different reaching value at DWORD " + x[prev].offset);
        }
        if (!needs.has(pair)) {
          needs.add(pair);
          added = true;
        }
      }
      if (added) pending.push(prev);
    }
  }
  return finish({kind: "temporary-lanes", instructions: edits.length,
    registers: [...registers].sort((a, b) => +a.slice(1) - +b.slice(1))}, edits);
}

if (typeof module !== "undefined" && module.exports) module.exports = checkShaderLayout;

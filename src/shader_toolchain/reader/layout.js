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
  function statistics() {
    return [left, right].map(side => {
      const bytes = side.chunks.get("STAT");
      check(bytes?.length === 148, "missing SM5 statistics");
      const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
      return Array.from({length: 37}, (_, j) => view.getUint32(j * 4, true));
    });
  }
  function flow() {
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
    return successors;
  }
  function guarded(changed) {
    check(changed.length <= 16, "too many changed instructions");
    const stats = statistics(), sides = [programs.a, programs.b];
    const temporaries = sides.map((p, index) => {
      check(p.temporaries.length === 1, "expected dcl_temps");
      const {count} = p.temporaries[0];
      check(count === stats[index][1], "STAT temporary count");
      for (const op of p.body) {
        for (const arg of op.args) {
          for (const reg of [arg, arg.relative]) {
            if (reg?.bank === "r") check(reg.indices[0] < count, "undeclared temporary");
          }
        }
      }
      return count;
    });
    const skip = 4 * (programs.a.temporaries[0].offset + 1);
    check(programs.a.temporaries[0].offset === programs.b.temporaries[0].offset &&
      same(left.code.subarray(0, 4), right.code.subarray(0, 4)) &&
      same(left.code.subarray(8, skip), right.code.subarray(8, skip)) &&
      same(left.code.subarray(skip + 4, 4 * x[0].offset), right.code.subarray(skip + 4, 4 * y[0].offset)),
      "different declarations");
    function category(op) {
      check(!op.flags && op.mode === op.name && ["r", "o"].includes(op.args[0]?.bank), "operation flags");
      for (const a of op.args) {
        const q = a.relative;
        check(!a.precision && ["r", "v", "o", "literal", "icb"].includes(a.bank) &&
          (!a.modifier || (op.name === "mov" && a.modifier === 1)) &&
          (!q || (a.bank === "icb" && ["r", "v"].includes(q.bank) && !q.precision && !q.modifier)),
          "unsupported operand");
      }
      const n = {mov: op.args[1]?.modifier ? 4 : 19, movc: 20, mul: 4, or: 6, and: 6}[op.name];
      check(n, "unsupported replacement");
      return n;
    }
    const expected = [...stats[0]];
    expected[1] = temporaries[1];
    const blocks = [];
    for (const i of changed) {
      --expected[category(x[i])];
      ++expected[category(y[i])];
      if (blocks.at(-1)?.end === i) ++blocks.at(-1).end;
      else blocks.push({start: i, end: i + 1});
    }
    check(same(expected, stats[1]), "unexpected STAT change");

    const key = (arg, i) => arg.slot + "." + "xyzw"[i];
    function registerOrder(a, b) {
      return a[0].localeCompare(b[0]) || Number(a.slice(1, -2)) - Number(b.slice(1, -2)) ||
        "xyzw".indexOf(a.at(-1)) - "xyzw".indexOf(b.at(-1));
    }
    function access(op) {
      const reads = new Set(), writes = new Set();
      function add(arg, dest) {
        if (arg.bank === "r" || arg.bank === "o") {
          for (const lane of arg.lanes) dest.add(key(arg, lane));
        }
      }
      op.args.forEach((a, i) => {
        add(a, i < destCount(op) ? writes : reads);
        if (a.relative) add(a.relative, reads);
      });
      return {reads, writes};
    }
    // Trace each changed destination forwards. Any path to a use before
    // the next write makes the value live. Include indirect addresses.
    const uses = sides.map(p => p.body.map(access)), edges = flow();
    function live(lane, start) {
      if (lane.startsWith("o")) return true;
      return uses.some(side => {
        const seen = new Set([start]);
        for (const i of seen) {
          if (side[i].reads.has(lane)) return true;
          if (!side[i].writes.has(lane)) for (const j of edges[i]) seen.add(j);
        }
        return false;
      });
    }

    // These expressions are also the labels in the case table. Keep MUL
    // and negation symbolic, with their original operand order and nesting.
    const all = "0xffffffff", none = "0";
    function literal(n) {
      return n === 0 ? none : "0x" + n.toString(16).padStart(8, "0");
    }
    function evaluate(p, start, end, inputs, outputs) {
      const values = new Map(inputs);
      function source(a, i) {
        const component = lane(a, i);
        const name = key(a, component);
        let value = values.get(name) ?? name;
        if (a.bank === "literal") value = literal(a.bits[component]);
        if (a.bank === "icb") {
          const index = a.indices[0];
          if (a.relative) {
            const offset = index ? " + " + index : "";
            value = "icb[" + source(a.relative, 0) + offset + "]." + "xyzw"[component];
          } else {
            check(index * 4 + component < p.constants.length, "immediate address");
            value = literal(p.constants[index * 4 + component]);
          }
        }
        return a.modifier ? "neg(" + value + ")" : value;
      }
      function alu(name, a, b, c) {
        if (name === "mov") return a;
        if (name === "mul") return "mul(" + a + ", " + b + ")";
        if (name === "movc") {
          check(a === all || a === none, "non-mask selection");
          return a === all ? b : c;
        }
        for (const [mask, other] of [[a, b], [b, a]]) {
          if (mask === all) return name === "and" ? other : all;
          if (mask === none) return name === "and" ? none : other;
        }
        check(false, "unknown bit mask");
      }
      for (const op of p.body.slice(start, end)) {
        const [dest, ...args] = op.args;
        check(dest.mask && dest.lanes.length && !dest.modifier, "destination mask");
        const updates = dest.lanes.map(i => {
          const value = alu(op.name, ...args.map(a => source(a, i)));
          check(value.length <= 1024, "expression too long");
          return [key(dest, i), value];
        });
        for (const [k, v] of updates) values.set(k, v);
      }
      return outputs.map(k => values.get(k) ?? k);
    }

    let tests = 0, cases = 0;
    const edits = blocks.map(({start, end}) => {
      const touched = uses.flatMap(side => side.slice(start, end));
      const reads = new Set(touched.flatMap(step => [...step.reads]));
      const writes = new Set(touched.flatMap(step => [...step.writes]));
      const outputs = [...writes].filter(k => live(k, end)).sort(registerOrder);
      check(outputs.length, "no live destinations");
      const cmp = x[start - 1];
      let guards = [];
      if (cmp?.name === "ieq") {
        check(!cmp.flags && !cmp.args.some(a => a.precision), "comparison flags");
        guards = [...uses[0][start - 1].writes].filter(k => reads.has(k)).sort(registerOrder);
      }
      const conditions = guards.map(guard => {
        const [dest, source, constant] = cmp.args;
        if (source.bank !== "v" || constant.bank !== "literal" || cmp.args.some(a => a.modifier)) return null;
        const i = dest.lanes.find(j => key(dest, j) === guard);
        return {input: key(source, lane(source, i)), value: constant.bits[lane(constant, i)]};
      });
      const rows = [];
      for (let mask = 0; mask < 2 ** guards.length; ++mask) {
        const bits = guards.map((_, i) => !!(mask & (1 << i)));
        const inputs = guards.map((k, i) => [k, bits[i] ? all : none]);
        const [a, b] = sides.map(p => evaluate(p, start, end, inputs, outputs));
        check(same(a, b), "different live result at DWORD " + x[start].offset);
        // Label conflicting equalities only after checking the row. The
        // identity holds without assuming those combinations are excluded.
        const conflict = conditions.some((c, i) => c && bits[i] && conditions.some((d, j) =>
          bits[j] && d?.input === c.input && d.value !== c.value));
        rows.push({bits, values: a, conflict});
      }
      tests += guards.length;
      if (guards.length) cases += rows.length;
      return {original: x[start].offset, rebuilt: y[start].offset, length: end - start,
        outputs, guards, conditions, rows, comparison: guards.length ? cmp.offset : null};
    });
    check(tests > 0, "missing comparisons");
    return finish({kind: "guarded", regions: blocks.length, tests, cases, temporaries}, edits);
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
    const [a, b] = statistics();
    for (let j = 0; j < 37; ++j) {
      const extra = Number(j === 0 || j === 19);
      check(a[j] + extra === b[j], "unexpected STAT change");
    }
    const component = dst.slot + "." + "xyzw"[lane];
    return finish({kind: claim.kind, rebuilt: op.offset, component},
      [{rebuilt: op.offset, name: "mov", reads: [component], writes: [component], producer: y[writer].offset}]);
  }
  check(x.length && x.length === y.length && left.program === right.program, "instruction count");
  const changed = x.flatMap((op, i) => same(op.words, y[i].words) ? [] : [i]);
  check(changed.length, "no instruction changes");

  if (claim.kind === "guarded") return guarded(changed);
  check(same(left.code.subarray(0, 4 * x[0].offset), right.code.subarray(0, 4 * y[0].offset)),
    "different declarations");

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
  const successors = flow();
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

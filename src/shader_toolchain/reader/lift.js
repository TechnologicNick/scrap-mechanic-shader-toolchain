"use strict";

// Bind each ordered obligation to a fresh execution of the two programs.
// The untrusted comments only suggest which phi variables and responses to
// pair. Never accept a substitution without reconstructing its obligations.
function checkShaderLift(programs, query, record, goals) {
  const node = typeof module !== "undefined" && module.exports;
  const w = (node ? require("./words.js") : shaderWords)(record.exact_bitfields === true);
  const execute = node ? require("./execute.js") : runShader;
  function check(condition, message) {
    if (!condition) throw new Error("DXBC translation · " + message);
  }
  const hints = {states: new Map(), quads: new Map()};
  for (const [, name, target] of query.matchAll(/^; invariant (\$phi_\S+) = (\S+)$/gm)) {
    check(!hints.states.has(name), "duplicate invariant");
    hints.states.set(name, target);
  }
  const reply = /^; matched response \$quad_rebuilt_(\S+)_([0-3]) = \$quad_original_(\S+)_\2$/gm;
  for (const [, key, c, original] of query.matchAll(reply)) {
    if (!hints.quads.has(key)) hints.quads.set(key, {key: original, channels: new Set()});
    const pair = hints.quads.get(key);
    check(pair.key === original && !pair.channels.has(+c), "inconsistent quad pairing");
    pair.channels.add(+c);
  }
  const a = execute(programs.a, programs.outputs, "original", w, hints);
  const b = execute(programs.b, programs.outputs, "rebuilt", w, hints);
  check(a.loops === b.loops && a.loops === record.loops, "loop count");
  check(a.quads.size === b.quads.size && a.quads.size === record.quad_calls, "quad count");
  check(a.events.length === b.events.length, "event count");
  check(a.events.filter(e => e.slot || e.kind.startsWith("sync")).length === record.memory_events,
    "memory event count");
  check(programs.outputs.size === record.output_lanes, "output count");

  const pending = new Map();
  for (const [label, x, y] of goals) {
    // The label of a constant invariant may describe the operation that
    // computed the preheader. The actual value is checked below.
    const normalized = label.replace(/^(loop \d+ \$phi_\S+) = \S+ (base|step)$/, "$1 $2");
    check(!pending.has(normalized), "duplicate goal " + label);
    pending.set(normalized, [w.importTerm(x), w.importTerm(y)]);
  }
  function expect(label, x, y) {
    const pair = pending.get(label);
    check(pair, "missing " + label);
    check(x === pair[0], "original expression for " + label);
    check(y === pair[1], "rebuilt expression for " + label);
    pending.delete(label);
  }
  const states = new Map([...a.states, ...b.states]);
  check(hints.states.size === record.invariants, "invariant count");
  for (const name of hints.states.keys()) {
    const entry = states.get(name);
    check(entry, "unknown loop lane " + name);
    const {number, initial, update, peer} = entry;
    const label = "loop " + number + " " + name;
    if (peer) {
      const other = states.get(peer);
      check(other && other.number === number && !other.hint, "invalid invariant representative");
      expect(label + " base", initial, other.initial);
      expect(label + " step", update, other.update);
    } else {
      expect(label + " base", initial, initial);
      expect(label + " step", update, initial);
    }
  }

  // Every reply is initially arbitrary. Corresponding calls can share it
  // only if their masks and inputs match in a common causal order.
  const owners = new Map(), graph = new Map();
  function addSite(key, event, result, replies) {
    check(!graph.has(key), "duplicate site");
    graph.set(key, {events: [event, result], deps: new Set()});
    for (const value of replies) {
      check(!owners.has(value) || owners.get(value) === key, "shared reply across calls");
      owners.set(value, key);
    }
  }
  function uniform(guard) {
    const seen = new Set(), stack = [guard];
    while (stack.length) {
      const term = stack.pop();
      if (seen.has(term)) continue;
      seen.add(term);
      if (!/^(#x[0-9a-f]{8}|f_cb\d+\.[xyzw]|=|bvand|bvnot)$/.test(term.op)) return false;
      stack.push(...term.args);
    }
    return true;
  }
  function pair(label, x, y, quad = false) {
    check(x.scope === y.scope && x.kind === y.kind && x.slot === y.slot &&
      x.args.length === y.args.length, "different sites at " + label);
    let g = x.guard, h = y.guard;
    if (quad && !pending.has(label + " guard")) {
      check(uniform(g) && uniform(h), "non-uniform masks for " + label);
      label += " when both active";
      g = h = w.and(g, h);
    } else expect(label + " guard", g, h);
    x.args.forEach((value, i) => {
      expect(label + " operand " + i, w.and(g, value), w.and(h, y.args[i]));
    });
  }
  for (const [i, x] of a.events.entries()) {
    const y = b.events[i];
    pair(("event " + i + " " + x.kind + " " + x.slot).trimEnd(), x, y);
    check(x.replies.length === y.replies.length && x.replies.every((v, j) => v === y.replies[j]),
      "different memory reply lanes");
    addSite(i, x, y, x.replies);
    if (i) graph.get(i).deps.add(i - 1);
  }
  const paired = new Map();
  for (const [key, {key: original, channels}] of hints.quads) {
    const x = a.quads.get(original), y = b.quads.get(key);
    check(x && y && !paired.has(original), "non-bijective quad match");
    for (const c of channels) {
      check(x.replies.has(c) && x.replies.get(c) === y.replies.get(c), "different quad reply lanes");
    }
    paired.set(original, y);
  }
  const unused = [...b.quads.values()].filter(e => !hints.quads.has(e.key));
  for (const [key, x] of a.quads) {
    let y = paired.get(key);
    if (!y) {
      // A completely unused response has no equation suggesting a pairing.
      // Choose only one matching the actual arguments in the ordered goals.
      const label = "quad " + key, separate = pending.has(label + " guard");
      const at = unused.findIndex(e => {
        if (x.kind !== e.kind || x.scope !== e.scope || x.args.length !== e.args.length) return false;
        if (separate && pending.get(label + " guard")[1] !== e.guard) return false;
        const mask = separate ? e.guard : w.and(x.guard, e.guard);
        const prefix = label + (separate ? "" : " when both active") + " operand ";
        return e.args.every((v, i) => pending.get(prefix + i)?.[1] === w.and(mask, v));
      });
      check(at >= 0, "missing match for " + label);
      [y] = unused.splice(at, 1);
    }
    pair("quad " + key, x, y, true);
    addSite(key, x, y, [...x.replies.values(), ...y.replies.values()]);
  }
  for (const [name, value] of a.outputs) expect("output " + name, value, b.outputs.get(name));
  check(!unused.length && !pending.size, "unmatched observations");

  // A cycle would let two future replies justify each other. Include the
  // total order of memory operations as well as data/control dependencies.
  for (const item of graph.values()) {
    const seen = new Set(), stack = item.events.flatMap(e => [e.guard, ...e.args]);
    while (stack.length) {
      const term = stack.pop();
      if (seen.has(term)) continue;
      seen.add(term);
      if (owners.has(term)) item.deps.add(owners.get(term));
      stack.push(...term.args);
    }
  }
  const done = new Set(), active = new Set();
  function visit(key) {
    if (done.has(key)) return;
    check(!active.has(key), "cyclic responses");
    active.add(key);
    for (const dep of graph.get(key).deps) visit(dep);
    active.delete(key);
    done.add(key);
  }
  for (const key of graph.keys()) visit(key);
  return {original: programs.a.body.length, rebuilt: programs.b.body.length,
    outputs: programs.outputs.size, sites: graph.size, loops: a.loops, invariants: hints.states.size};
}

if (typeof module !== "undefined" && module.exports) module.exports = checkShaderLift;

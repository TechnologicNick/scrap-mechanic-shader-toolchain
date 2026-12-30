"use strict";

// Execute a decoded SM5 program on symbolic words. Reconstruct structured
// blocks first, so joins and loop write sets come from the binary itself.
function runShader(program, outputs, side, w, hints) {
  function check(condition, message) {
    if (!condition) throw new Error("DXBC " + side + " · " + message);
  }
  const destinations = {imul:["imul_hi", "imul"], umul:["umul_hi", "imul"],
    udiv:["udiv", "urem"], sincos:["sin", "cos"], swapc:["swapc", "swapc"]};
  const dimensions = {2:[1, 1], 3:[2, 2], 5:[3, 3], 6:[3, 3], 7:[2, 1], 8:[3, 2], 10:[4, 3]};
  const signed = new Set(["iadd", "imad", "imul", "ineg", "ilt", "ige", "imax", "imin", "itof"]);
  const trace = {events: [], quads: new Map(), states: new Map(), outputs: new Map(), loops: 0};
  const returns = [], scope = [], sequence = new Map();
  const {zero, ones, literal, node, compute, select, and, or, invert, live} = w;
  const previous = (state, key) => state.get(key) || node("$undefined_" + side + "_" + key);
  const component = lane => "." + "xyzw"[lane];
  let state = new Map(), guard = ones;

  function arrayKeys(arg, lane) {
    const layout = program.arrays.get(arg.slot);
    check(layout && lane < layout.width, "indexable register shape");
    const rows = arg.relative ? Array.from({length: layout.count}, (_, i) => i) : [arg.indices[1]];
    check(arg.relative || rows[0] < layout.count, "register index");
    return rows.map(i => arg.slot + "_" + i + component(lane));
  }
  function targets(dest, lane) {
    check(!dest.modifier && (dest.mask || dest.bank.startsWith("depth")), "write mask");
    if (dest.bank === "x") return arrayKeys(dest, lane);
    check(["r", "o", "depth", "depthLE", "depthGE"].includes(dest.bank), "destination file");
    return [dest.slot + component(lane)];
  }
  function index(arg) {
    const offset = arg.indices.at(-1);
    if (!arg.relative) return literal(offset);
    const base = read(arg.relative, 0);
    return offset ? compute("iadd", [base, literal(offset)]) : base;
  }
  function swizzle(arg, lane) {
    check(!arg.mask && [1, 4].includes(arg.lanes.length), "source swizzle");
    return arg.lanes[arg.lanes.length === 1 ? 0 : lane];
  }
  function source(arg, lane) {
    const key = arg.slot + component(lane);
    switch (arg.bank) {
      case "literal": return literal(arg.bits[lane]);
      case "r": case "o": return previous(state, key);
      case "v": case "thread": case "group": case "local": case "flat": return node("$input_" + key);
      case "cb": return compute(key, [index(arg)]);
      case "icb": case "x": {
        const constants = arg.bank === "icb";
        const values = constants
          ? program.constants.filter((_, i) => i % 4 === lane).map(literal)
          : arrayKeys(arg, lane).map(k => previous(state, k));
        if (arg.relative) return compute("lookup_" + values.length, [index(arg), ...values]);
        const value = values[constants ? arg.indices[0] : 0];
        check(value, "table index");
        return value;
      }
      default: check(false, "source file " + arg.bank);
    }
  }
  function read(arg, lane, integer = false) {
    let v = source(arg, swizzle(arg, lane));
    if (arg.precision) v = compute("precision" + arg.precision, [v]);
    if (arg.modifier & 2) {
      check(!integer, "integer absolute modifier");
      v = compute("fabs", [v]);
    }
    if (arg.modifier & 1) v = compute(integer ? "ineg" : "fneg", [v]);
    return v;
  }
  const vector = (arg, n) => Array.from({length: n}, (_, i) => read(arg, i));

  function event(kind, args = [], slot = "", replies = []) {
    trace.events.push({kind, scope: scope.join("."), guard, args, slot, replies});
  }
  function resource(arg) {
    check(!arg.modifier && !arg.precision && ["g", "u", "s", "t"].includes(arg.bank), "resource");
    return arg.slot;
  }
  function store(op) {
    const [dest, addr, value, data] = op.args;
    const slot = resource(dest), shape = program.shapes.get(slot);
    check(dest.bank === "u" || dest.bank === "g", "mutable resource");
    if (op.name.startsWith("atomic_")) {
      check(shape === 12 && !dest.lanes.length, "atomic access");
      return event(op.name, [...vector(addr, 2), read(value, 0)], slot);
    }
    check(dest.mask && dest.lanes.length, "store write mask");
    let args;
    if (op.name === "store_structured" && shape === 12) args = [read(addr, 0), read(value, 0)];
    else {
      check(op.name === "store_uav_typed" && dimensions[shape], "store dimension");
      args = vector(addr, dimensions[shape][0]);
    }
    const mask = dest.lanes.map(i => "xyzw"[i]).join("");
    event(op.name + "_" + mask, [...args, ...dest.lanes.map(i => read(data || value, i))], slot);
  }
  function site(op) {
    const prefix = [op, ...scope].join("_");
    const count = (sequence.get(prefix) || 0) + 1;
    sequence.set(prefix, count);
    return prefix + "_site" + count;
  }
  function quad(kind, args, channels) {
    const key = site(kind), replies = new Map();
    const pair = side === "rebuilt" && hints.quads.get(key);
    for (const c of channels) {
      const match = pair && pair.channels.has(c);
      const name = match ? "original_" + pair.key : side + "_" + key;
      replies.set(c, node("$quad_" + name + "_" + c));
    }
    trace.quads.set(key, {key, kind, args, replies, guard, scope: scope.join(".")});
    return replies;
  }
  function texture(op) {
    const [dest, address, ...extra] = op.args;
    const args = [], name = op.name;
    let mode = op.mode, binding;
    if (name === "ld_structured") {
      const [index, buffer] = extra;
      binding = buffer;
      check(program.shapes.get(resource(buffer)) === 12, "structured buffer");
      args.push(read(address, 0), read(index, 0));
    } else if (name === "ld") {
      binding = extra[0];
      const dim = program.shapes.get(resource(binding));
      if (dim === 1) args.push(read(address, 0));
      else {
        check([2, 3, 5, 7, 8].includes(dim), "load dimension");
        args.push(...vector(address, dimensions[dim][0]), read(address, 3));
      }
    } else {
      const offset = name.includes("_po") ? extra.shift() : null;
      const sampler = extra[1];
      binding = extra[0];
      const shape = dimensions[program.shapes.get(resource(binding))];
      check(shape && sampler.bank === "s", "sample dimension");
      mode += "_" + resource(sampler) + "_" + sampler.lanes.join("");
      args.push(...vector(address, shape[0]));
      if (offset) args.push(...vector(offset, 2));
      for (const param of extra.slice(2)) args.push(...vector(param, name === "sample_d" ? shape[1] : 1));
    }
    const channels = [...new Set(dest.lanes.map(i => swizzle(binding, i)))].sort();
    const slot = resource(binding);
    let result = new Map();
    if (binding.bank === "t") {
      const func = mode + "_" + slot;
      if (["sample", "sample_b", "sample_c"].includes(name)) result = quad(func, args, channels);
      else for (const c of channels) result.set(c, compute(func + "_" + c, args));
    } else {
      check(["u", "g"].includes(binding.bank) && name === "ld_structured", "memory read");
      // Both sides use this reply only after the ordered memory events match.
      const label = "$response_original_" + site(slot);
      for (const c of channels) result.set(c, node(label + "_" + c));
      const mask = channels.map(i => "xyzw"[i]).join("");
      event(mode + "_" + mask, args, slot, [...result.values()]);
    }
    return i => result.get(swizzle(binding, i));
  }

  function prepareWrite(op) {
    const names = destinations[op.name] || [op.name];
    const src = op.args.slice(names.length);
    const dests = op.args.slice(0, names.length);
    const precision = op.args.some(a => a.precision) ? "_mp" + op.args.map(a => a.precision).join("") : "";
    const writes = [];
    dests.forEach((dest, which) => {
      if (dest.bank === "null") return;
      check(dest.lanes.length, "empty destination");
      for (const lane of dest.lanes) {
        const keys = targets(dest, lane);
        writes.push({dest, which, lane, keys});
      }
    });
    function alu(which, lane) {
      const opName = names[which];
      if (opName.startsWith("dp")) {
        const n = Number(opName[2]);
        return compute(opName + precision, [...vector(src[0], n), ...vector(src[1], n)]);
      }
      const args = src.map(a => read(a, lane, signed.has(op.name)));
      const [a, b, c] = args;
      if (opName === "mov") return a;
      if (opName === "movc") return select(a, b, c);
      if (opName === "swapc") return which ? select(a, b, c) : select(a, c, b);
      if (opName.startsWith("deriv_")) return quad(opName, args, [0]).get(0);
      return compute(opName + precision, args);
    }
    function run() {
      const pending = new Map();
      const load = /^(sample|gather|ld)/.test(op.name) && texture(op);
      for (const {dest, which, lane, keys} of writes) {
        let v = load ? load(lane) : alu(which, lane);
        if (op.flags & 8192) v = compute("sat", [v]);
        if (op.flags & (1 << (lane + 19))) v = compute("precise", [v]);
        if (dest.precision) v = compute("precision" + dest.precision, [v]);
        keys.forEach((key, row) => {
          check(!pending.has(key), "overlapping destinations");
          const value = dest.relative
            ? select(w.eq(index(dest), literal(row)), v, previous(state, key)) : v;
          pending.set(key, value);
        });
      }
      for (const [k, v] of pending) state.set(k, v);
    }
    return {run, writes: writes.flatMap(entry => entry.keys)};
  }

  const snapshot = () => ({guard, state: new Map(state)});
  function join(paths, lane) {
    let v = previous(paths.at(-1).state, lane);
    for (let i = paths.length - 2; i >= 0; --i) {
      v = select(paths[i].guard, previous(paths[i].state, lane), v);
    }
    return v;
  }
  const union = paths => paths.map(path => path.guard).reduce(or);
  function condition(op) {
    if (!op.args.length) return ones;
    const mask = live(read(op.args[0], 0));
    return op.flags & 0x40000 ? mask : invert(mask);
  }
  function branch(op, yes, no, loop) {
    const test = condition(op), before = snapshot();
    const left = and(guard, test), right = and(guard, invert(test));
    guard = left;
    run(yes, loop);
    const taken = snapshot();
    guard = right;
    state = before.state;
    run(no, loop);
    guard = taken.guard === left && guard === right ? before.guard : or(taken.guard, guard);
    for (const key of new Set([...state.keys(), ...taken.state.keys()])) {
      state.set(key, select(test, previous(taken.state, key), previous(state, key)));
    }
  }
  function iteration(block) {
    const number = trace.loops++, header = [], loop = {exits: [], next: []};
    const incoming = guard;
    scope.push(number);
    event("enter");
    for (const key of block.writes) {
      const initial = previous(state, key), name = "$phi_" + side + "_" + number + "_" + key;
      const hint = hints.states.get(name);
      // A hint can only request a constant lane or equality to another
      // header lane. The relation checker proves both base and step.
      const match = hint && /^\$phi_(?:original|rebuilt)_(\d+)_/.exec(hint);
      const peer = match && +match[1] === number ? hint : null;
      state.set(key, peer ? node(peer) : hint ? initial : node(name));
      const entry = {key, number, name, initial, peer, hint};
      header.push(entry);
      trace.states.set(name, entry);
    }
    run(block, loop);
    check(loop.exits.length, "loop without a break");
    loop.next.push(snapshot());
    guard = union(loop.next);
    event("repeat");
    scope.pop();
    guard = incoming;
    for (const lane of header) {
      lane.update = join(loop.next, lane.key);
      state.set(lane.key, join(loop.exits, lane.key));
    }
  }
  function transfer(op, loop) {
    const take = condition(op);
    if (op.name === "discard") {
      check(!loop, "discard inside loop");
      event("discard", [take]);
      return;
    }
    const fall = and(guard, invert(take));
    guard = and(guard, take);
    if (op.name.startsWith("ret")) {
      check(!loop, "return inside loop");
      returns.push(snapshot());
    } else {
      check(loop, "transfer outside loop");
      const exit = op.name.startsWith("break");
      event(exit ? "break" : "continue");
      (exit ? loop.exits : loop.next).push(snapshot());
    }
    guard = fall;
  }
  function run(block, loop) {
    for (const fn of block.code) fn(loop);
  }
  const flow = new Set(["break", "breakc", "continue", "continuec", "ret", "retc", "discard"]);
  let cursor = 0;
  function block() {
    const body = {code: [], writes: new Set()};
    function include(child) {
      for (const k of child.writes) body.writes.add(k);
      return child;
    }
    while (cursor < program.body.length) {
      const op = program.body[cursor];
      if (["else", "endif", "endloop"].includes(op.name)) break;
      ++cursor;
      if (op.name === "if") {
        const yes = include(block());
        let no = {code: []};
        if (program.body[cursor]?.name === "else") {
          ++cursor;
          no = include(block());
        }
        check(program.body[cursor++]?.name === "endif", "missing endif");
        body.code.push(loop => branch(op, yes, no, loop));
      } else if (op.name === "loop") {
        const child = include(block());
        check(program.body[cursor++]?.name === "endloop", "missing endloop");
        body.code.push(() => iteration(child));
      } else if (flow.has(op.name)) {
        body.code.push(loop => transfer(op, loop));
      } else if (op.name === "sync") {
        body.code.push(() => event("sync_" + op.flags.toString(16)));
      } else if (/^(store_|atomic_)/.test(op.name)) {
        body.code.push(() => store(op));
      } else if (op.name !== "nop") {
        body.code.push(include(prepareWrite(op)).run);
      }
    }
    return body;
  }
  const root = block();
  check(cursor === program.body.length, "unbalanced control flow");
  run(root, null);
  for (const [lane, semantic] of outputs) {
    check(!trace.outputs.has(semantic), "duplicate output semantic");
    trace.outputs.set(semantic, join(returns, lane));
  }
  trace.outputs.set("return", union(returns));
  return trace;
}

if (typeof module !== "undefined" && module.exports) module.exports = runShader;

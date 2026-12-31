"use strict";

// An independent, deliberately small checker for the generated SMT-LIB subset.
// Parse the complete formula. Every accepted definition is acyclic. Equal keys
// mean equal values by congruence, never by approximate floating-point math.
// A second pass can send the ordered terms, before any rewrites, to the
// binary interpreter. Its job is to check what the formula actually covers.
function checkShaderQuery(query, disabled = new Set(), inspect = null) {
  const values = new Map(), arities = new Map(), nodes = new Map();
  const laws = new Map(), rules = new Map(), goals = [];
  const restored = new Map(), enabled = new Set();
  function requireThat(ok, detail) {
    if (!ok) throw new Error("Cannot check query · " + detail);
  }
  // The key consists of an operator with a fixed result sort (no colons)
  // and a list of integer node IDs. Map compares the complete keys.
  function intern(op, args = [], sort = "W") {
    const key = op + ":" + args.map(x => x.id).join(",");
    if (!nodes.has(key)) nodes.set(key, {op, args, sort, id: nodes.size});
    return nodes.get(key);
  }
  const zero = intern("#x00000000"), ones = intern("#xffffffff");
  function literal(value) {
    return intern("#x" + (value >>> 0).toString(16).padStart(8, "0"));
  }
  function unsigned(term) {
    return parseInt(term.op.slice(2), 16);
  }
  function rule(name, result) {
    rules.set(name, (rules.get(name) || 0) + 1);
    return result;
  }
  function negate(p) {
    return p.op === "not" ? rule("Double negation", p.args[0]) : intern("not", [p], "Bool");
  }
  function select(test, yes, no) {
    if (test.op === "not") {
      [test, yes, no] = [test.args[0], no, yes];
      rule("Complementary test");
    }
    if (yes.op === "ite" && yes.args[0] === test) yes = rule("Repeat true branch", yes.args[1]);
    if (no.op === "ite" && no.args[0] === test) no = rule("Repeat false branch", no.args[2]);
    // FXC can guard two cases together, then choose the value for each lane.
    // Keep the inner test first, even when both cases can be true. Use
    // intern directly so these local rewrites never expand an OR tree.
    if (test.op === "or" && yes.op === "ite" && test.args.includes(yes.args[0])) {
      const [first, a, b] = yes.args;
      const other = test.args[first === test.args[0] ? 1 : 0];
      return rule("Guarded cases", intern("ite", [first, a, intern("ite", [other, b, no])]));
    }
    if (no.op === "ite" && no.args[1] === yes) {
      const either = apply("or", [test, no.args[0]]);
      return rule("Shared case result", intern("ite", [either, yes, no.args[2]]));
    }
    if (no === zero && yes.op === "ite" && yes.args[1] === ones && yes.args[2] === zero) {
      return rule("Nested mask", select(apply("and", [test, yes.args[0]]), ones, zero));
    }
    if (yes === zero && no.op === "ite" && no.args[1] === ones && no.args[2] === zero) {
      return rule("Nested mask", select(apply("and", [negate(test), no.args[0]]), ones, zero));
    }
    if (yes === no) return rule("Equal branches", yes);
    return intern("ite", [test, yes, no]);
  }
  function apply(op, args) {
    const [x, y] = args;
    function type(...types) {
      requireThat(args.length === types.length && args.every((v, i) => v.sort === types[i]), op);
    }
    if (arities.has(op)) {
      requireThat(args.length === arities.get(op) && args.every(v => v.sort === "W"), op);
      return intern(op, args);
    }
    if (op === "not") {
      type("Bool");
      return negate(x);
    }
    if (op === "ite") {
      type("Bool", "W", "W");
      return select(x, y, args[2]);
    }
    if (op === "and" || op === "or") {
      type("Bool", "Bool");
      // x != c and x == d, with two distinct literal bit patterns.
      if (op === "and") {
        for (const [a, b] of [[x, y], [y, x]]) {
          if (a.op !== "not") continue;
          const eq = a.args[0];
          if (eq.op === "=" && b.op === "=" && eq.args[0] === b.args[0] &&
              eq.args[1].op.startsWith("#") && b.args[1].op.startsWith("#") &&
              eq.args[1] !== b.args[1]) return rule("Distinct literals", b);
        }
      }
      if (op === "and" && x.op === "not" && y.op === "not") {
        return rule("De Morgan", negate(apply("or", [x.args[0], y.args[0]])));
      }
      return intern(op, x.id > y.id ? [y, x] : [x, y], "Bool");
    }
    if (op === "bvnot" || op === "bvneg") {
      type("W");
      if (!inspect && x.op.startsWith("#")) {
        return rule("Word constant", literal(op === "bvnot" ? ~unsigned(x) : -unsigned(x)));
      }
      return intern(op, args);
    }
    type("W", "W");
    if (op === "=" || op === "distinct") {
      const eq = intern("=", x.op.startsWith("#") ? [y, x] : [x, y], "Bool");
      return op === "=" ? eq : negate(eq);
    }
    if (op === "bvuge") return rule("Unsigned comparison", negate(intern("bvult", args, "Bool")));
    if (/^bv[su](lt|gt|ge)$/.test(op)) return intern(op, args, "Bool");
    requireThat(/^bv(and|or|xor|add|mul|udiv|urem|shl|ashr|lshr)$/.test(op), op);
    if (!inspect && x.op.startsWith("#") && y.op.startsWith("#")) {
      const a = unsigned(x), b = unsigned(y);
      // SMT-LIB shifts saturate at the word width. JavaScript wraps the
      // amount modulo 32, so handle out-of-range amounts explicitly.
      if (op === "bvand") return rule("Word constant", literal(a & b));
      if (op === "bvshl") return rule("Word constant", literal(b < 32 ? a << b : 0));
      if (op === "bvlshr") return rule("Word constant", literal(b < 32 ? a >>> b : 0));
      if (op === "bvashr") return rule("Word constant", literal(a >> Math.min(31, b)));
    }
    if (!inspect && op === "bvand") {
      for (const [shift, mask] of [[x, y], [y, x]]) {
        if (shift.op !== "bvlshr" || !shift.args[1].op.startsWith("#") ||
            !mask.op.startsWith("#")) continue;
        const n = unsigned(shift.args[1]);
        const possible = n < 32 ? 0xffffffff >>> n : 0;
        if ((possible & ~unsigned(mask)) === 0) return rule("High field", shift);
      }
    }
    if (op === "bvadd" && !inspect) {
      // BV32 addition is associative, including across wraparound. Sort a
      // multiset, never a set. Keep a large sum opaque to bound expansion
      // when the same intermediate is added to itself many times.
      const parts = args.flatMap(v => v.op === "sum32" ? v.args : [v]);
      if (parts.length <= 32) {
        let offset = 0;
        const terms = [];
        for (const v of parts) {
          if (v.op.startsWith("#")) offset = (offset + parseInt(v.op.slice(2), 16)) >>> 0;
          else terms.push(v);
        }
        if (offset || !terms.length) terms.push(literal(offset));
        const sum = terms.length === 1 ? terms[0] : intern("sum32", terms.sort((a, b) => a.id - b.id));
        return rule("Modular word sum", sum);
      }
    }
    if (op === "bvmul" && x.id > y.id) return rule("Word product", intern(op, [y, x]));
    if (op === "bvxor" && x.op === "bvxor" && x.args[1] === y) {
      return rule("Repeated XOR", x.args[0]);
    }
    if (op === "bvand" && y.op === "ite" && y.args[1] === ones && y.args[2] === zero) {
      return rule("Apply mask", select(y.args[0], x, zero));
    }
    if (op === "bvor") {
      if (x === zero || y === zero) return rule("OR with zero", x === zero ? y : x);
      if (x.op === "ite" && y.op === "ite" && x.args[0] === y.args[0] &&
          (x.args[1] === ones || y.args[1] === ones) &&
          (x.args[2] === ones || y.args[2] === ones)) return rule("Complementary masks", ones);
    }
    return intern(op, args);
  }

  function word(name) {
    if (/^#x[0-9a-f]{8}$/.test(name)) return intern(name);
    requireThat(values.has(name), "unknown value " + name);
    return values.get(name);
  }
  function parse(text) {
    // The encoder's only 64-bit subterm. Keep the two high products opaque
    // and distinct. Their internal extensions can't appear anywhere else.
    const high = /^\(\(_ extract 63 32\) \(bvmul \(\(_ (sign|zero)_extend 32\) ([^ ()]+)\) \(\(_ \1_extend 32\) ([^ ()]+)\)\)\)$/.exec(text);
    if (high) {
      const args = [word(high[2]), word(high[3])];
      requireThat(args.every(v => v.sort === "W"), "high product");
      return intern(high[1] + "_high", args);
    }
    const parts = text.match(/[()]|[^ ()]+/g) || [];
    let i = 0;
    function read() {
      if (parts[i] !== "(") return word(parts[i++]);
      ++i;
      const op = parts[i++], args = [];
      while (i < parts.length && parts[i] !== ")") args.push(read());
      requireThat(parts[i++] === ")", "unbalanced term");
      const checked = apply(op, args);
      return inspect ? intern(op, args, checked.sort) : checked;
    }
    const result = read();
    requireThat(i === parts.length, "extra tokens");
    return result;
  }
  function define(name, value, sort = "W") {
    requireThat(!values.has(name) && value.sort === sort, "bad definition of " + name);
    values.set(name, value);
  }

  requireThat(!/[^\x20-\x7e\n]/.test(query), "unsupported character");
  const lines = query.split("\n").filter(line => line && !line.startsWith(";"));
  let index = 0;
  function expect(line) {
    requireThat(lines[index++] === line, "expected " + line);
  }
  expect("(set-logic QF_UFBV)");
  expect("(define-sort W () (_ BitVec 32))");
  for (; index < lines.length && lines[index] !== "(assert (or"; ++index) {
    const line = lines[index];
    let m;
    if ((m = /^\(declare-fun (f_[\w.]+) \((W(?: W)*)\) W\)$/.exec(line))) {
      requireThat(!arities.has(m[1]), "duplicate declaration");
      arities.set(m[1], m[2].split(" ").length);
    } else if ((m = /^\(declare-const (\$[\w.]+) W\)$/.exec(line))) {
      define(m[1], intern(m[1]));
    } else if ((m = /^\(define-fun ([vp]\d+) \(\) (W|Bool) (.+)\)$/.exec(line))) {
      requireThat(m[1][0] === (m[2] === "W" ? "v" : "p"), "definition sort");
      define(m[1], parse(m[3]), m[2]);
    } else if ((m = /^\(declare-const (v\d+) W\)$/.exec(line))) {
      // Only a checked permutation of THIS definition can be a premise.
      // Keep MAD's addend fixed. Exchange two complete vectors for DPn.
      const name = m[1];
      const premise = /^\(assert \(= (v\d+) \(f_(\w+) ([^()]+)\)\)\) ; symmetry of \2 at \1, oriented by (v\d+)$/.exec(lines[++index]);
      const raw = /^\(assert \(= (v\d+) \(f_(\w+) ([^()]+)\)\)\) ; definition$/.exec(lines[++index]);
      requireThat(raw && premise && raw[1] === name && premise[1] === name && raw[2] === premise[2], "premise");
      requireThat(values.get(premise[4])?.sort === "W", "orientation reference");
      const op = raw[2], base = op.replace(/_mp\d+$/, "");
      const a = raw[3].split(" "), b = premise[3].split(" ");
      const width = /^dp[234]$/.test(base) ? Number(base[2]) : 1;
      const swapped = [...a.slice(width, width * 2), ...a.slice(0, width), ...a.slice(width * 2)];
      requireThat(/^(add|mul|min|max|mad|dp[234])$/.test(base) &&
        a.length === (base === "mad" ? 3 : width * 2) && a.length === b.length &&
        b.every((v, i) => v === swapped[i]), "invalid swap");
      // Both raw and oriented expressions equal the declared word. With
      // the premise removed only the original definition is available.
      const skip = disabled.has(op) || disabled.has(name);
      if (skip) {
        restored.set(line, {
          premise: lines[index - 1], raw: lines[index],
          definition: "(define-fun " + name + " () W (f_" + op + " " + raw[3] + "))",
        });
      } else enabled.add(op);
      const expression = apply("f_" + op, (inspect || skip ? a : b).map(word));
      define(name, expression);
      laws.set(op, (laws.get(op) || 0) + 1);
    } else requireThat(false, "unsupported command at line " + (index + 1));
  }
  expect("(assert (or");
  for (; index < lines.length && lines[index] !== "))"; ++index) {
    const m = /^  \(distinct (\S+) (\S+)\) ; (.+)$/.exec(lines[index]);
    requireThat(m, "bad goal");
    const a = word(m[1]), b = word(m[2]);
    requireThat(a.sort === "W" && b.sort === "W", "goal sort");
    goals.push({label: m[3], names: [m[1], m[2]], proved: a === b});
  }
  expect("))");
  expect("(check-sat)");
  requireThat(index === lines.length && goals.length, "incomplete query or trailing commands");
  const result = {goals, laws, rules, terms: nodes.size, definitions: values.size};
  if (restored.size) {
    // Export exactly this experiment. Keep the two binary hashes, source
    // offsets, induction notes and every goal. Only replace validated swap
    // blocks by their original ordered definitions.
    const source = query.split("\n"), kept = [];
    for (let i = 0; i < source.length; ++i) {
      const line = source[i], replacement = restored.get(line);
      if (replacement) {
        requireThat(source[++i] === replacement.premise && source[++i] === replacement.raw,
          "non-contiguous swap block");
        kept.push(replacement.definition);
      } else {
        const law = /^; Requires symmetric (\w+)$/.exec(line);
        if (!law || enabled.has(law[1])) kept.push(line);
      }
    }
    result.selection = kept.join("\n");
  }
  if (inspect) result.translation = inspect(goals.map(g => [g.label, ...g.names.map(word)]));
  return result;
}

// Read both programs from the directory in the captured binaries. In
// particular, do not trust a highlighted row or a supplied chunk offset.
function checkContainer(bytes) {
  function check(condition) {
    if (!condition) throw new Error("Malformed DXBC in snapshot");
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const u32 = at => view.getUint32(at, true);
  const tag = at => String.fromCharCode(...bytes.subarray(at, at + 4));
  check(bytes.length >= 32 && tag(0) === "DXBC" && u32(20) === 1 && u32(24) === bytes.length);
  const count = u32(28);
  let end = 32 + 4 * count;
  check(end <= bytes.length);
  const offsets = Array.from({length: count}, (_, i) => u32(32 + 4 * i));
  const chunks = new Map();
  for (const at of offsets.sort((a, b) => a - b)) {
    check(at >= end && at + 8 <= bytes.length && !chunks.has(tag(at)));
    end = at + 8 + u32(at + 4);
    check(end <= bytes.length);
    chunks.set(tag(at), bytes.subarray(at + 8, end));
  }
  check(chunks.has("SHEX") !== chunks.has("SHDR"));
  const program = chunks.has("SHEX") ? "SHEX" : "SHDR";
  const code = chunks.get(program);
  check(code.length >= 8 && u32(code.byteOffset - bytes.byteOffset + 4) * 4 === code.length);
  return {chunks, program, code};
}

async function shaderHash(raw) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", raw));
  return Array.from(digest, n => n.toString(16).padStart(2, "0")).join("");
}

// Re-expand what the reader actually displays. Only read the module's line
// dictionary and files. No use of the captured FXC input to fill missing text.
function displayedInputs(view, row) {
  function check(condition, name) {
    if (!condition) throw new Error("Displayed HLSL mismatch · " + name);
  }
  function source(indices, newline = true) {
    const text = indices.map(i => {
      check(Number.isInteger(i) && typeof view.lines[i] === "string", "line index");
      return view.lines[i];
    });
    return text.join("\n") + (text.length && newline ? "\n" : "");
  }
  function expand(files) {
    const seen = new Set(), stack = new Set();
    const paths = new Map(files.map((file, i) => [file.path, i]));
    check(paths.size === files.length, "duplicate source");
    function visit(i) {
      const file = files[i];
      check(file && !stack.has(i), "missing or cyclic include");
      stack.add(i);
      seen.add(i);
      const body = source(file.lines, file.finalNewline);
      const result = body.replace(/^\s*#include\s+"([^"]+)"\s*$/gm, (_, name) => {
        const parts = file.path.split("/").slice(0, -1);
        for (const step of name.replaceAll("\\", "/").split("/")) {
          if (step === "..") check(parts.pop(), name);
          else if (step && step !== ".") parts.push(step);
        }
        const target = paths.get(parts.join("/"));
        check(target !== undefined && (!file.includes || file.includes[name] === target), name);
        return visit(target).trimEnd();
      });
      stack.delete(i);
      return result;
    }
    const input = visit(0);
    check(seen.size === files.length, "unreferenced source");
    return input;
  }
  check(view.name === row.source_name, "module");
  const code = view.code[row.selector];
  const paths = [row.source, row.bindings, ...row.libraries];
  check(code?.length === paths.length + 2, "file count");
  const input = expand(paths.map((path, i) => ({path, lines: code[i]})));
  if (!row.sharedInput) return {input};
  check(view.shared[0]?.path === row.source_name + ".hlsl", "shared entry point");
  const defines = row.defines.map(token => {
    const i = token.indexOf("=");
    return "#define " + (i < 0 ? token + " 1" : token.slice(0, i) + " " + token.slice(i + 1)) + "\n";
  });
  const shared = "// Recovered compile definitions.\n" + defines.join("") + expand(view.shared);
  return {input, shared};
}

async function verifyDisplayedInputs(view, row, snapshot) {
  const {input, shared} = displayedInputs(view, row);
  if (input !== snapshot.input || row.selector !== snapshot.record.selector) {
    throw new Error("Displayed standalone HLSL differs from FXC input");
  }
  if (shared && await shaderHash(new TextEncoder().encode(shared)) !== row.sharedInput) {
    throw new Error("Displayed shared HLSL differs from FXC input");
  }
  return shared;
}

async function checkShaderPacking(snapshot, original) {
  const decode = base64 => Uint8Array.from(atob(base64), ch => ch.charCodeAt(0));
  const same = (a, b) => !!a && !!b && a.length === b.length && a.every((v, i) => v === b[i]);
  function check(test, why) {
    if (!test) throw new Error("DXBC packing mismatch · " + why);
  }
  for (const [side, entry] of Object.entries(snapshot.packing)) {
    check(side === "fxc" || side === "restored", "unknown binary");
    const ordered = side === "restored";
    check(!ordered || snapshot.record.status !== "conditional" || snapshot.restored, "missing restored output");
    const program = ordered && snapshot.restored ? snapshot.restored : snapshot;
    const input = decode(program.rebuilt.binary);
    const packed = entry.binary === undefined ? input : decode(entry.binary);
    const before = checkContainer(input), after = checkContainer(packed);
    const r = entry.record;
    const target = ordered && snapshot.restored ? snapshot.record.restored : snapshot.record;
    check(/^[0-9a-f]{64}$/.test(entry.cache_sha256) && target.rebuilt_sha256 === r.pack_input_sha256 &&
      await shaderHash(input) === r.pack_input_sha256 && await shaderHash(packed) === r.packed_dxbc_sha256,
      "fingerprint");
    check(same(input, packed) === r.packed_exact && same(original, packed) === r.packed_matches_original,
      "byte comparison");
    const tags = new Set([...before.chunks.keys(), ...after.chunks.keys()]);
    const changed = [...tags].filter(t => !same(before.chunks.get(t), after.chunks.get(t))).sort();
    check(!changed.length === r.packed_chunks_exact && same(changed, r.packed_added_signatures), "chunk list");
    if (changed.length) {
      const empty = [0, 0, 0, 0, 8, 0, 0, 0];
      check(same(changed, ["ISGN", "OSGN"]) && before.code[2] === 5 && before.code[3] === 0 &&
        !before.chunks.has("ISGN") && !before.chunks.has("OSGN") &&
        ["ISGN", "OSGN", "ISG1", "OSG1"].every(name => same(empty, after.chunks.get(name))),
        "only empty legacy signatures on compute programs can be added");
    }
  }
}

async function checkShaderSnapshot(snapshot) {
  const {record, original, rebuilt, input, query} = snapshot;
  function check(ok, detail) {
    if (!ok) throw new Error("Snapshot mismatch · " + detail);
  }
  function same(a, b) {
    return !!a && !!b && a.length === b.length && a.every((v, i) => v === b[i]);
  }
  const bytes = side => Uint8Array.from(atob(side.binary), ch => ch.charCodeAt(0));
  const a = bytes(original), b = bytes(rebuilt);
  const left = checkContainer(a), right = checkContainer(b);
  const exact = same(a, b), program = left.program === right.program && same(left.code, right.code);
  const names = new Set([...left.chunks.keys(), ...right.chunks.keys()]);
  const changed = [...names].filter(k => !same(left.chunks.get(k), right.chunks.get(k))).sort();
  check(exact === record.dxbc_exact && program === record.program_exact &&
    !changed.length === record.chunks_exact && same(changed, record.changed_chunks), "binary comparison");
  check(!changed.includes("SFI0"), "feature flags");
  const parts = {original: a, rebuilt: b, source: input};
  if (query) parts.query = query;
  await Promise.all(Object.entries(parts).map(async ([name, data]) => {
    const raw = typeof data === "string" ? new TextEncoder().encode(data) : data;
    check(await shaderHash(raw) === record[name + "_sha256"], name + " fingerprint");
  }));
  if (snapshot.packing) await checkShaderPacking(snapshot, a);
  const node = typeof module !== "undefined" && module.exports;
  const programs = exact ? null :
    (node ? require("./binary.js") : readShaderPair)(left, right, record, !!record.layout);
  if ("layout" in record) {
    const stats = ["self-copy", "guarded"].includes(record.layout?.kind);
    const expected = stats ? [left.program, "STAT"] : [left.program];
    check(record.layout && record.status === "proved" && same(changed, expected), "layout claim");
  }
  if (program) {
    check(!query && !record.assumptions.length &&
      record.status === (exact ? "dxbc-exact" : "program-exact"), "binary result");
    return {checkedBytes: exact ? a.length : left.code.length, exact};
  }
  check(query?.startsWith("; Original DXBC SHA256 " + record.original_sha256 + "\n" +
    "; Rebuilt DXBC SHA256 " + record.rebuilt_sha256 + "\n"), "formula inputs");
  const proof = checkShaderQuery(query);
  check(proof.goals.length === record.obligations, "obligation count");
  const assumptions = [...proof.laws.keys()].sort().map(op => "symmetric-" + op);
  check(same(assumptions, record.assumptions), "assumptions");
  if (record.symmetry_instances) {
    check(Object.keys(record.symmetry_instances).length === proof.laws.size &&
      [...proof.laws].every(([op, n]) => record.symmetry_instances[op] === n), "premise counts");
  }
  check(record.status === (proof.laws.size ? "conditional" : "proved"), "proof category");
  const audit = node ? require("./lift.js") : checkShaderLift;
  proof.translation = checkShaderQuery(query, new Set(),
    goals => audit(programs, query, record, goals)).translation;
  if (record.layout) {
    const explain = node ? require("./layout.js") : checkShaderLayout;
    proof.layout = explain(left, right, programs, record.layout);
  }
  return proof;
}

// Expose the result of the optional compiler pass as its own comparison.
// An unchanged shader continues to use its original FXC evidence.
function restoredSnapshot(raw) {
  if (!raw.restored && !raw.record.restored) return raw;
  if (!raw.restored || !raw.record.restored) throw new Error("Missing ordered evidence");
  return {
    ...raw.restored, input: raw.input, original: raw.original, record: raw.record.restored,
  };
}

// Check raw token spans, without trusting the line listings, offsets or source
// mapping from the viewer. This test is in addition to validating both proofs.
function checkShaderOrder(raw) {
  const ordered = restoredSnapshot(raw), from = raw.record, to = ordered.record;
  function check(condition, message) {
    if (!condition) throw new Error("Operand order · " + message);
  }
  function same(a, b) {
    return a.length === b.length && a.every((v, i) => v === b[i]);
  }
  if (ordered === raw) {
    check(!from.assumptions.length, "missing restored output for a conditional shader");
    return;
  }
  const plan = to.operand_order;
  check(from.status === "conditional" && to.ordered_only === true && !to.assumptions.length &&
    ["dxbc-exact", "program-exact", "proved"].includes(to.status), "unexpected proof pair");
  for (const key of ["selector", "source_name", "stage", "entry_point", "profile", "compiler_flags",
    "bundle_index", "source_sha256", "original_sha256"]) check(from[key] === to[key], key);
  check(same(from.defines, to.defines) && plan?.fxc_sha256 === from.rebuilt_sha256, "FXC reference");
  const read = typeof module !== "undefined" && module.exports ? require("./binary.js") : readShaderPair;
  const parse = side => checkContainer(Uint8Array.from(atob(side.binary), c => c.charCodeAt(0)));
  const left = parse(raw.rebuilt), right = parse(ordered.rebuilt);
  check(same([...left.chunks.keys()], [...right.chunks.keys()]), "changed DXBC layout");
  const {a, b} = read(left, right, {profile: from.profile, changed_chunks: []}, true);
  const changes = new Map();
  let last = 1;
  for (const pair of plan.swaps) {
    const [offset, mask] = pair;
    check(Array.isArray(pair) && pair.length === 2 && Number.isInteger(offset) && offset > last &&
      Number.isInteger(mask) && mask > 0 && mask < 16, "invalid swap plan");
    changes.set(offset, mask);
    last = offset;
  }
  const start = a.body[0].offset * 4;
  check(start === b.body[0].offset * 4 &&
    same(left.code.subarray(8, start), right.code.subarray(8, start)), "changed declarations");
  let next = 0, splits = 0;
  for (const op of a.body) {
    const out = b.body[next++], mask = changes.get(op.offset);
    const where = "at FXC DWORD " + op.offset;
    if (!mask) {
      check(out && same(op.words, out.words), "unexpected instruction change " + where);
      continue;
    }
    changes.delete(op.offset);
    const [dst, x, y] = op.args;
    const full = op.words[1] >>> 4 & 15;
    check(["add", "mul", "mad", "min", "max", "dp2", "dp3", "dp4"].includes(op.name) &&
      op.args.every(d => !d.precision) && dst.mask && ["r", "o"].includes(dst.bank) && !(mask & ~full),
      "invalid permutation " + where);
    function verify(piece, written, flip, interleaved = false) {
      const expected = op.operands.map(v => v.slice());
      expected[0][0] = (expected[0][0] & ~240) | (written << 4);
      if (interleaved) {
        check(x.slot === y.slot && ["v", "r"].includes(x.bank) && x.modifier === y.modifier &&
          !x.mask && !y.mask && x.lanes.length === 4 && y.lanes.length === 4, "incompatible swizzles");
        for (const lane of dst.lanes) {
          if (!(mask & (1 << lane))) continue;
          for (const i of [1, 2]) {
            const shift = 4 + lane * 2;
            expected[i][0] = (expected[i][0] & ~(3 << shift)) | (op.args[3 - i].lanes[lane] << shift);
          }
        }
      } else if (flip) [expected[1], expected[2]] = [expected[2], expected[1]];
      check(piece && piece.words[0] === op.words[0] &&
        expected.every((t, i) => same(t, piece.operands[i])), "unexpected tokens " + where);
    }
    if (full === mask) {
      verify(out, full, true);
      continue;
    }
    check(!op.name.startsWith("dp") && !(op.flags & ~0x2000), "invalid split " + where);
    const first = out.words[1] >>> 4 & 15;
    if (first === full) {
      verify(out, full, false, true);
      continue;
    }
    check((first === mask || first === (full ^ mask)) && op.args.every(d => !d.relative),
      "incorrect split " + where);
    const second = b.body[next++];
    verify(out, first, first === mask);
    verify(second, full ^ first, first !== mask);
    for (const arg of second.args.slice(1)) {
      if (arg.slot !== dst.slot) continue;
      for (const lane of second.args[0].lanes) {
        const c = arg.lanes[arg.lanes.length === 1 ? 0 : lane];
        check(Number.isInteger(c) && !(first & (1 << c)), "split read after write " + where);
      }
    }
    ++splits;
  }
  check(!changes.size && next === b.body.length && splits === plan.splits, "plan coverage");
  for (const [tag, bytes] of left.chunks) {
    if (tag === left.program) continue;
    const expected = bytes.slice();
    if (tag === "STAT" && splits) {
      check(expected.length === 148, "STAT layout");
      const view = new DataView(expected.buffer);
      for (const at of [0, 16]) view.setUint32(at, view.getUint32(at, true) + splits, true);
    }
    check(same(expected, right.chunks.get(tag)), "changed " + tag);
  }
  check(!splits || left.chunks.has("STAT"), "missing STAT");
}

async function checkRestoredSnapshot(raw) {
  const ordered = restoredSnapshot(raw);
  if (ordered !== raw) {
    const primary = await checkShaderSnapshot(raw);
    if (!primary.goals?.every(goal => goal.proved)) throw new Error("Raw FXC proof did not close");
  }
  checkShaderOrder(raw);
  return checkShaderSnapshot(ordered);
}

// Node can run the exact same checker over offline bundles without a browser.
if (typeof module !== "undefined" && module.exports) {
  module.exports = {checkShaderQuery, checkShaderSnapshot, restoredSnapshot, checkRestoredSnapshot,
    verifyDisplayedInputs};
}

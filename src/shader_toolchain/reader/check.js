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

async function checkShaderSnapshot({record, original, rebuilt, input, query}) {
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
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", raw));
    check(Array.from(digest, n => n.toString(16).padStart(2, "0")).join("") === record[name + "_sha256"],
      name + " fingerprint");
  }));
  const node = typeof module !== "undefined" && module.exports;
  const programs = exact ? null :
    (node ? require("./binary.js") : readShaderPair)(left, right, record);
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
  return proof;
}

// Node can run the exact same checker over offline bundles without a browser.
if (typeof module !== "undefined" && module.exports) {
  module.exports = {checkShaderQuery, checkShaderSnapshot};
}

"use strict";

// Compare the expressions independently reconstructed from DXBC to the
// *ordered* SMT goals. Never apply an arithmetic premise during this check.
// Embed Bool as a mask and normalize logic to AND/inversion. No solver,
// tolerance, register alignment or value-numbering hint is needed here.
function shaderWords(exactBitfields = false) {
  const values = new Map(), decoded = new Map();
  function node(op, args = [], mask = false) {
    const key = op + ":" + args.map(x => x.id).join(",");
    if (!values.has(key)) values.set(key, {op, args, mask, id: values.size});
    return values.get(key);
  }
  const zero = node("#x00000000", [], true), ones = node("#xffffffff", [], true);
  function literal(n) {
    return node("#x" + (n >>> 0).toString(16).padStart(8, "0"));
  }
  function invert(x) {
    if (x === zero || x === ones) return x === zero ? ones : zero;
    return x.op === "bvnot" ? x.args[0] : node("bvnot", [x], x.mask);
  }
  function order(a, b) {
    return a.id < b.id ? [a, b] : [b, a];
  }
  function and(a, b) {
    if (a === zero || b === ones || a === b) return a;
    if (b === zero || a === ones) return b;
    return node("bvand", order(a, b), a.mask && b.mask);
  }
  function or(a, b) {
    return invert(and(invert(a), invert(b)));
  }
  function eq(a, b) {
    if (a === zero && b.mask) return invert(b);
    if (b === zero && a.mask) return invert(a);
    return node("=", order(a, b), true);
  }
  function live(x) {
    return x.mask ? x : invert(eq(x, zero));
  }
  function select(test, x, y) {
    const p = live(test);
    if (x === y || p === ones) return x;
    if (p === zero) return y;
    if (p.op === "bvnot") return select(p.args[0], y, x);
    if (y === zero) return and(p, x);
    if (x === zero) return and(invert(p), y);
    if (/^bv[us][lg]t$/.test(p.op) && p.args[0] === x && p.args[1] === y) {
      return node("choose_" + p.op, order(x, y));
    }
    return node("ite", [p, x, y]);
  }
  function apply(op, args) {
    const [x, y, z] = args;
    switch (op) {
      case "and": case "bvand": return and(x, y);
      case "or": case "bvor": return or(x, y);
      case "not": case "bvnot": return invert(x);
      case "ite": return select(x, y, z);
      case "=": return eq(x, y);
      case "distinct": return invert(eq(x, y));
      case "f_float_eq":
        if (args.length !== 2) throw new Error("DXBC translation · floating-point comparison arity");
        return node(op, order(x, y));
      case "bvadd": case "bvmul": case "bvxor": return node(op, order(x, y));
      default: return node(op, args, /^bv[su](lt|gt|ge)$/.test(op));
    }
  }
  // Normalize only the parsed term DAG. SMT command grammar, sorts,
  // declaration order and both sides of each swap were already checked.
  function importTerm(root) {
    const stack = [root];
    while (stack.length) {
      const t = stack.at(-1);
      if (decoded.has(t)) {
        stack.pop();
        continue;
      }
      const missing = t.args.find(x => !decoded.has(x));
      if (missing) stack.push(missing);
      else {
        decoded.set(t, apply(t.op, t.args.map(x => decoded.get(x))));
        stack.pop();
      }
    }
    return decoded.get(root);
  }

  const exact = {
    and:"bvand", or:"bvor", not:"bvnot", xor:"bvxor", iadd:"bvadd", imul:"bvmul",
    udiv:"bvudiv", ineg:"bvneg", ieq:"=", ine:"distinct", ige:"bvsge", ilt:"bvslt",
    uge:"bvuge", ult:"bvult"
  };
  const shifts = {ishl:"bvshl", ishr:"bvashr", ushr:"bvlshr"};
  const bounds = {imin:"bvslt", imax:"bvsgt", umin:"bvult", umax:"bvugt"};
  function bitfield(op, [bits, start, src, dest]) {
    const width = and(bits, literal(31)), offset = and(start, literal(31));
    if (op === "ibfe") {
      // Shift the original sign in if the field runs past the high bit.
      // These are SMT shifts, so padding by 32 clears a zero-width field.
      const pad = apply("bvadd", [literal(32), node("bvneg", [width])]);
      const high = node("bvashr", [src, offset]);
      return node("bvashr", [node("bvshl", [high, pad]), pad]);
    }
    const low = apply("bvadd", [node("bvshl", [literal(1), width]), ones]);
    if (op === "ubfe") return and(node("bvlshr", [src, offset]), low);
    const mask = node("bvshl", [low, offset]);
    return or(and(node("bvshl", [src, offset]), mask), and(dest, invert(mask)));
  }
  function compute(op, args) {
    const [x, y, z] = args;
    if (exact[op]) return apply(exact[op], args);
    if (shifts[op]) return node(shifts[op], [x, and(y, literal(31))]);
    if (exactBitfields && ["ubfe", "ibfe", "bfi"].includes(op)) return bitfield(op, args);
    if (bounds[op]) return select(apply(bounds[op], args), x, y);
    switch (op) {
      case "eq": case "ne": {
        const test = live(apply("f_float_eq", args));
        return op === "eq" ? test : invert(test);
      }
      case "lt": case "ge": return live(node("f_" + op, args));
      case "fneg": return apply("bvxor", [x, literal(0x80000000)]);
      case "fabs": return and(x, literal(0x7fffffff));
      case "imad": case "umad": return apply("bvadd", [apply("bvmul", [x, y]), z]);
      case "imul_hi": return node("sign_high", args);
      case "umul_hi": return node("zero_high", args);
      case "urem": return select(eq(y, zero), ones, node("bvurem", args));
      default: return node("f_" + op, args);
    }
  }
  return {node, literal, zero, ones, and, or, invert, live, select, eq, compute, importTerm};
}

if (typeof module !== "undefined" && module.exports) module.exports = shaderWords;

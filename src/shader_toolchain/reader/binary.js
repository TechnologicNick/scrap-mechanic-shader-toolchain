"use strict";

// Portable reader for the SM5 programs in a proof. Decode the two raw binaries,
// never the disassembly or the offsets supplied for the side-by-side view.
// Field definitions: Microsoft d3d11TokenizedProgramFormat.hpp.
function readShaderPair(left, right, record, keepTokens = false) {
  function check(condition, message) {
    if (!condition) throw new Error("DXBC check · " + message);
  }
  function words(bytes) {
    check(bytes && bytes.length % 4 === 0, "expected whole DWORDs");
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    return Uint32Array.from({length: bytes.length / 4}, (_, i) => view.getUint32(i * 4, true));
  }
  const version = words(left.code)[0];
  const profile = {0x50: "ps_5_0", 0x10050: "vs_5_0", 0x50050: "cs_5_0"}[version];
  check(profile && words(right.code)[0] === version && record.profile === profile, "shader profile");
  const known = ["RDEF", "ISGN", "OSGN", "ISG1", "OSG1", "STAT", "SFI0", "SHEX", "SHDR"];
  check([...left.chunks.keys(), ...right.chunks.keys()].every(k => known.includes(k)), "unknown chunk");

  // A deliberately narrower ABI test than D3DReflect. Require byte-identical
  // reflection, flags and signatures. D3DCompressShaders can insert legacy
  // empty signatures in a compute program which already has extended ones.
  function empty(chunk) {
    return chunk?.length === 8 && words(chunk)[0] === 0 && words(chunk)[1] === 8;
  }
  for (const k of record.changed_chunks) {
    if (k === "STAT" || k === left.program) continue;
    const extended = k.slice(0, 3) + "1";
    check(profile === "cs_5_0" && ["ISGN", "OSGN"].includes(k) &&
      left.chunks.has(k) !== right.chunks.has(k) && empty(left.chunks.get(k) || right.chunks.get(k)) &&
      empty(left.chunks.get(extended)) && empty(right.chunks.get(extended)), "different " + k);
  }
  check(left.program === right.program, "different program formats");
  if (record.program_exact) return null;

  function outputs() {
    const result = new Map(), extended = left.chunks.has("OSG1");
    const bytes = left.chunks.get(extended ? "OSG1" : "OSGN");
    if (profile === "cs_5_0" && !bytes) return result;
    check(!(extended && left.chunks.has("OSGN")), "ambiguous output signature");
    const fields = words(bytes), stride = extended ? 8 : 6;
    check(fields[1] === 8 && 2 + fields[0] * stride <= fields.length, "output signature size");
    for (let i = 0; i < fields[0]; ++i) {
      let at = 2 + i * stride;
      if (extended) check(fields[at++] === 0, "nonzero output stream");
      const address = fields[at], end = bytes.indexOf(0, address);
      check(end > address && end - address <= 255, "semantic name");
      const semantic = String.fromCharCode(...bytes.subarray(address, end)).toUpperCase();
      const slot = fields[at + 4];
      const special = {SV_DEPTH: "depth", SV_DEPTHGREATEREQUAL: "depthGE", SV_DEPTHLESSEQUAL: "depthLE"};
      const name = slot === 0xffffffff ? special[semantic] : "o" + slot;
      check(name, "unhandled special output");
      const mask = fields[at + 5], written = (mask & 15) & ~(mask >>> 8);
      for (let j = 0; j < 4; ++j) {
        if (!(written & (1 << j))) continue;
        const suffix = "." + "xyzw"[j];
        check(!result.has(name + suffix), "overlapping output");
        result.set(name + suffix, semantic + fields[at + 1] + suffix);
      }
    }
    return result;
  }

  // Group opcodes by the number of encoded operands. Inspect control bits
  // independently of the length so extra source operands cannot go unnoticed.
  const table = new Map();
  function opcodes(count, names) {
    for (const [id, name] of Object.entries(names)) table.set(+id, {name, count});
  }
  opcodes(0, {2:"break", 7:"continue", 18:"else", 21:"endif", 22:"endloop", 48:"loop",
    58:"nop", 62:"ret", 190:"sync"});
  opcodes(1, {3:"breakc", 8:"continuec", 13:"discard", 31:"if", 63:"retc"});
  opcodes(2, {11:"deriv_rtx", 12:"deriv_rty", 25:"exp", 26:"frc", 27:"ftoi", 28:"ftou",
    40:"ineg", 43:"itof", 47:"log", 54:"mov", 59:"not", 64:"round_ne", 65:"round_ni",
    66:"round_pi", 67:"round_z", 68:"rsq", 75:"sqrt", 86:"utof",
    122:"deriv_rtx_coarse", 123:"deriv_rtx_fine", 124:"deriv_rty_coarse", 125:"deriv_rty_fine",
    129:"rcp", 130:"f32tof16", 131:"f16tof32", 134:"countbits", 135:"firstbit_hi",
    136:"firstbit_lo", 141:"bfrev"});
  opcodes(3, {0:"add", 1:"and", 14:"div", 15:"dp2", 16:"dp3", 17:"dp4", 24:"eq",
    29:"ge", 30:"iadd", 32:"ieq", 33:"ige", 34:"ilt", 36:"imax", 37:"imin", 39:"ine",
    41:"ishl", 42:"ishr", 45:"ld", 49:"lt", 51:"min", 52:"max", 56:"mul", 57:"ne",
    60:"or", 77:"sincos", 79:"ult", 80:"uge", 83:"umax", 84:"umin", 85:"ushr", 87:"xor",
    164:"store_uav_typed", 173:"atomic_iadd", 176:"atomic_umax"});
  opcodes(4, {35:"imad", 38:"imul", 50:"mad", 55:"movc", 69:"sample", 78:"udiv",
    81:"umul", 82:"umad", 109:"gather4", 138:"ubfe", 139:"ibfe", 167:"ld_structured",
    168:"store_structured"});
  opcodes(5, {70:"sample_c", 71:"sample_c_lz", 72:"sample_l", 74:"sample_b", 126:"gather4_c",
    127:"gather4_po", 140:"bfi", 142:"swapc"});
  opcodes(6, {73:"sample_d", 128:"gather4_po_c"});

  function readProgram(bytes) {
    const code = words(bytes), declarations = [], body = [], arrays = new Map(), shapes = new Map();
    const files = {0:"r", 1:"v", 2:"o", 3:"x", 4:"literal", 6:"s", 7:"t", 8:"cb", 9:"icb",
      12:"depth", 13:"null", 30:"u", 31:"g", 32:"thread", 33:"group", 34:"local", 36:"flat",
      38:"depthGE", 39:"depthLE"};
    const constants = [], temporaries = [];
    let pc = 2, limit = 2;
    function next() {
      check(pc < limit, "short instruction at " + pc);
      return code[pc++];
    }
    function operand(nested = false) {
      const field = next(), kind = (field >>> 12) & 255, bank = files[kind];
      const dim = (field >>> 20) & 3, n = field & 3, select = (field >>> 2) & 3;
      const rank = [3, 8].includes(kind) ? 2 : [0, 1, 2, 6, 7, 9, 30, 31].includes(kind) ? 1 : 0;
      check(bank && dim === rank, "register file or rank");
      let lanes = [], mask = false, modifier = 0, precision = 0;
      if (n === 1) lanes = [0];
      else if (n === 2) {
        const xyzw = [0, 1, 2, 3];
        if (kind === 4) lanes = xyzw;
        else if (select === 0) {
          mask = true;
          lanes = xyzw.filter(i => field & (16 << i));
        } else if (select === 1) lanes = xyzw.map(i => (field >>> (4 + i * 2)) & 3);
        else if (select === 2) lanes = [(field >>> 4) & 3];
        else check(false, "component selection");
      } else check(n === 0, "component count");
      if (field >>> 31) {
        const ext = next();
        check((ext & ~0x1c0c0) === 1, "operand extension");
        modifier = (ext >>> 6) & 3;
        precision = (ext >>> 14) & 7;
        check([0, 1, 2, 4, 5].includes(precision), "operand precision");
      }
      const indices = [];
      let relative = null;
      for (let i = 0; i < dim; ++i) {
        const form = (field >>> (22 + 3 * i)) & 7;
        check([0, 2, 3].includes(form), "index encoding");
        indices.push(form === 2 ? 0 : next());
        if (form) {
          check(!nested && i === dim - 1 && ["cb", "icb", "x"].includes(bank), "relative index");
          relative = operand(true);
        }
      }
      const bits = kind === 4 ? lanes.map(next) : [];
      const slot = bank + (dim ? indices[0] : "");
      return {bank, slot, lanes, mask, modifier, precision, indices, relative, bits};
    }
    while (pc < code.length) {
      const offset = pc, token = code[pc++], opcode = token & 2047;
      const size = opcode === 53 ? code[pc] : (token >>> 24) & 127;
      limit = offset + size;
      check(size > 0 && limit <= code.length, "instruction boundary at " + offset);
      if (!table.has(opcode)) {
        check(!body.length, "unexpected opcode " + opcode);
        if (opcode === 53) {
          check((token >>> 11) === 3 && size % 4 === 2 && !constants.length, "constant data");
          ++pc;
          while (pc < limit) constants.push(code[pc++]);
        } else if (opcode === 104) {
          check(size === 2, "temporary count");
          temporaries.push({offset, count: code[pc]});
        } else if (opcode === 105) {
          const key = "x" + next(), count = next(), width = next();
          check(size === 4 && count > 0 && count <= 4096 && width > 0 && width <= 4 && !arrays.has(key),
            "indexable temporary shape");
          arrays.set(key, {count, width});
        } else {
          check([88, 89, 90, 95, 96, 97, 98, 99, 100, 101, 102, 103, 106, 155, 156, 158, 160, 162]
            .includes(opcode), "unknown declaration " + opcode);
          declarations.push(code.subarray(offset, limit).join(","));
          if ([88, 156, 158, 160, 162].includes(opcode)) {
            shapes.set(operand().slot, opcode >= 158 ? 12 : (token >>> 11) & 31);
          }
        }
        pc = limit;
        continue;
      }
      const {name, count} = table.get(opcode), flags = token & 0x00fff800;
      const allowed = name === "sync" ? 0x7800 : count === 1 ? 0x40000 :
        !count || /^(store_|atomic_)/.test(name) ? 0 : 0x782000;
      check(!(flags & ~allowed), "instruction flags at " + offset);
      let extension = token, mode = name;
      while (extension >>> 31) {
        extension = next();
        check(/^(sample|gather|ld)/.test(name) && [1, 2, 3].includes(extension & 63), "opcode extension");
        mode += "_" + extension.toString(16).padStart(8, "0");
      }
      const ranges = keepTokens ? [] : null;
      const args = Array.from({length: count}, () => {
        const start = pc, arg = operand();
        if (ranges) ranges.push(code.subarray(start, pc));
        return arg;
      });
      check(pc === limit, "unused instruction words");
      const inst = {offset, name, flags, args, mode};
      if (ranges) {
        inst.operands = ranges;
        inst.words = code.subarray(offset, limit);
      }
      body.push(inst);
    }
    check(body.at(-1)?.name === "ret", "no final return");
    return {body, arrays, constants, shapes, temporaries, declarations: declarations.sort().join(";")};
  }
  const a = readProgram(left.code), b = readProgram(right.code);
  check(a.declarations === b.declarations, "external declarations differ");
  return {a, b, outputs: outputs()};
}

if (typeof module !== "undefined" && module.exports) module.exports = readShaderPair;

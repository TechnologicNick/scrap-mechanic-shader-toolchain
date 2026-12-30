"use strict";

// Decode the optional SM5 reflection records from each side independently.
// Labels annotate physical slots. They never enter alignment or validation.
function shaderSlots(side) {
  function chunk(tag) {
    const [offset, size] = side.chunks[tag];
    const bytes = side.bytes.subarray(offset, offset + size);
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    function word(i) { return view.getUint32(i, true); }
    function half(i) { return view.getUint16(i, true); }
    function text(i) {
      const end = bytes.indexOf(0, i);
      if (end < i || end - i > 512) throw new RangeError("Invalid reflection name");
      return String.fromCharCode(...bytes.subarray(i, end));
    }
    function table(at, stride, count, read) {
      if (at + count * stride > size) throw new RangeError("Invalid reflection table");
      return Array.from({length: count}, (_, i) => read(at + i * stride));
    }
    return {word, half, text, table};
  }

  const io = new Map(), bindings = new Map(), buffers = new Map();
  for (const [prefix, bank] of [["ISG", "v"], ["OSG", "o"]]) {
    const extended = !!side.chunks[prefix + "1"];
    const tag = prefix + (extended ? "1" : "N");
    if (!side.chunks[tag]) continue;
    const {word, text, table} = chunk(tag);
    table(word(4), extended ? 32 : 24, word(0), at => {
      if (extended) at += 4;
      const slot = word(at + 16);
      if (slot === 0xffffffff) return;
      const name = text(word(at)) + word(at + 4);
      const mask = word(at + 20);
      for (let i = 0; i < 4; ++i) {
        if (mask & (1 << i)) io.set(bank + slot + "." + "xyzw"[i], name);
      }
    });
  }
  if (!side.chunks.RDEF) return {io, bindings, buffers};
  const {word, half, text, table} = chunk("RDEF");
  // RD11 records carry their own widths. SM5.1 has a different layout.
  if (half(16) !== 0x500 || word(28) !== 0x31314452 ||
      [60, 24, 32, 40, 36, 12].some((n, i) => word(32 + 4 * i) !== n)) {
    return {io, bindings, buffers};
  }
  const banks = ["cb", "t", "t", "s", "u", "t", "u", "t", "u", "u", "u", "u"];
  const cbSlots = new Map();
  table(word(12), 32, word(8), at => {
    const name = text(word(at)), bank = banks[word(at + 4)];
    const slot = word(at + 20), count = word(at + 24);
    if (!bank || count > 128) return;
    if (bank === "cb") cbSlots.set(name, bank + slot);
    for (let i = 0; i < count; ++i) {
      bindings.set(bank + (slot + i), count === 1 ? name : name + "[" + i + "]");
    }
  });

  // Member offsets are relative to the containing record. Cbuffer arrays
  // advance by a whole number of 16-byte registers, including the tail pad.
  const types = new Map();
  function layout(at, depth = 0) {
    if (depth > 32) throw new RangeError("Nested reflection type");
    if (types.has(at)) return types.get(at);
    const kind = half(at), rows = half(at + 4), cols = half(at + 6), count = half(at + 8);
    let extent, children = [];
    if (kind === 5) {
      children = table(word(at + 12), 12, half(at + 10), member => ({
        name: text(word(member)), offset: word(member + 8), type: layout(word(member + 4), depth + 1),
      }));
      extent = children.reduce((n, c) => Math.max(n, c.offset + c.type.size), 0);
    } else if (kind <= 3 && [1, 2, 3, 19].includes(half(at + 2))) {
      // bool, int, float or uint. Matrix rows or columns are register-aligned.
      extent = kind === 2 ? 16 * (rows - 1) + 4 * cols :
        kind === 3 ? 16 * (cols - 1) + 4 * rows : 4 * cols;
    } else throw new RangeError("Unsupported cbuffer layout");
    const stride = Math.ceil(extent / 16) * 16;
    const size = extent + Math.max(0, count - 1) * stride;
    if (!extent || size > 65536) throw new RangeError("Invalid cbuffer layout");
    const type = {size, count, stride, children, kind, rows, cols};
    types.set(at, type);
    return type;
  }
  table(word(4), 24, word(0), at => {
    const slot = cbSlots.get(text(word(at)));
    if (!slot || word(at + 20) !== 0) return;
    const fields = table(word(at + 8), 40, word(at + 4), entry => ({
      name: text(word(entry)), offset: word(entry + 4),
      size: word(entry + 8), type: layout(word(entry + 16)),
    }));
    buffers.set(slot, fields);
  });
  return {io, bindings, buffers};
}

function slotField(fields, offset) {
  const field = fields?.find(f => offset >= f.offset && offset < f.offset + f.size);
  if (!field || field.type.size > field.size) return "";
  function descend(type, name, byte) {
    if (type.count) {
      name += "[" + Math.floor(byte / type.stride) + "]";
      byte %= type.stride;
    }
    if (type.kind === 5) {
      const child = type.children.find(c => byte >= c.offset && byte < c.offset + c.type.size);
      return child ? descend(child.type, name + "." + child.name, byte - child.offset) : "";
    }
    if (type.kind === 2 || type.kind === 3) {
      if (byte % 16 >= 4 * (type.kind === 2 ? type.cols : type.rows)) return "";
      name += (type.kind === 2 ? " row " : " column ") + Math.floor(byte / 16);
    } else if (byte >= type.cols * 4) return "";
    return name;
  }
  return descend(field.type, field.name, offset - field.offset);
}

const slotCache = new WeakMap();
function operandNames(side, instruction) {
  if (!slotCache.has(side)) {
    try {
      slotCache.set(side, shaderSlots(side));
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      slotCache.set(side, null);
    }
  }
  const slots = slotCache.get(side);
  if (!slots) return "";
  const result = new Set();
  const pattern = /\b((?:cb|[votsu])\d+)\b(?:\[([^\]]+)\])?(?:\.([xyzw]+))?/gi;
  const declaration = instruction.trimStart().startsWith("dcl_");
  for (const [, token, index, swizzle] of instruction.matchAll(pattern)) {
    const id = token.toLowerCase(), binding = slots.bindings.get(id);
    const constant = id.startsWith("cb") && !declaration && /^\d+$/.test(index);
    if (/^[vo]/.test(id) || constant) {
      const groups = new Map();
      for (const [i, component] of [..."xyzw"].entries()) {
        if (swizzle && !swizzle.includes(component)) continue;
        const name = constant ? slotField(slots.buffers.get(id), Number(index) * 16 + 4 * i) :
          slots.io.get(id + "." + component);
        if (name) groups.set(name, (groups.get(name) || "") + component);
      }
      for (const [name, mask] of groups) {
        const label = constant ? id + "[" + index + "]" : id;
        result.add(label + (mask === "xyzw" ? "" : "." + mask) + " → " + name);
      }
      if (groups.size) continue;
    }
    if (binding) result.add(id + " → " + binding);
  }
  return [...result].join(" · ");
}

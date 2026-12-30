"use strict";

// Extract navigation targets from the readable layouts, including declarations
// moved into the neighboring bindings file. Line numbers are one-based.
function symbolsIn(lines, file) {
  const targets = new Map();
  let buffer = false;
  lines.forEach((text, index) => {
    if (/^cbuffer\s+/.test(text)) buffer = true;
    if (/^}/.test(text)) buffer = false;
    const declaration = text.match(/^(?:struct|cbuffer)\s+(\w+)/)
      || text.match(/^(?:typedef\s+\w+|#define)\s+(\w+)/)
      || text.match(/^(?:(?:static|const|inline|precise|groupshared)\s+)*\w+(?:<[^>]+>)?\s+(\w+)\s*(?:\(|\[|=|:)/)
      || (buffer && text.match(/^\s+(?:\w+\s+|}\s*)(\w+)(?:\[\w+\])?\s*(?::\s*packoffset|;)/));
    if (declaration && !targets.has(declaration[1])) {
      targets.set(declaration[1], {file, line: index + 1});
    }
  });
  return targets;
}

function inactiveLines(file, column) {
  const inactive = new Set();
  for (const [first, last, mask] of file.guards) {
    if (mask[column] === "0") {
      for (let i = first; i <= last; ++i) inactive.add(i);
    }
  }
  return inactive;
}

function sharedSymbols(files, lines, offset, column) {
  const symbols = new Map();
  files.forEach((source, i) => {
    const inactive = inactiveLines(source, column);
    const active = source.lines.map((line, j) => inactive.has(j + 1) ? "" : lines[line]);
    for (const [name, location] of symbolsIn(active, offset + i)) {
      if (!symbols.has(name)) symbols.set(name, location);
    }
  });
  return symbols;
}

// Keep long vendor headers responsive. Bound the LCS table after removing
// common lines from either end. Every changed line remains visible even if
// a pair of very different files exceeds the table limit.
function lineDiff(before, after, maxCells = 3000000) {
  const rows = [];
  let i = 0, j = 0;
  let endA = before.length, endB = after.length;
  const keep = () => rows.push({line: ++j, text: before[i++], kind: ""});
  const drop = () => rows.push({line: ++i, text: before[i - 1], kind: "remove"});
  const add = () => rows.push({line: ++j, text: after[j - 1], kind: "add"});
  while (i < endA && j < endB && before[i] === after[j]) keep();
  while (i < endA && j < endB && before[endA - 1] === after[endB - 1]) {
    --endA;
    --endB;
  }
  const start = i;
  const width = endB - j + 1;
  const size = width * (endA - i + 1);
  if (size <= maxCells && i < endA && j < endB) {
    const table = new Uint16Array(size);
    for (let a = endA - 1; a >= start; --a) {
      for (let b = endB - 1; b >= start; --b) {
        const index = (a - start) * width + b - start;
        table[index] = before[a] === after[b] ? 1 + table[index + width + 1]
          : Math.max(table[index + width], table[index + 1]);
      }
    }
    while (i < endA && j < endB) {
      const index = (i - start) * width + j - start;
      if (before[i] === after[j]) keep();
      else if (table[index + width] >= table[index + 1]) drop();
      else add();
    }
  }
  while (i < endA) drop();
  while (j < endB) add();
  while (i < before.length) keep();
  return rows;
}

function escapeCode(text) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

const hlslType = /^(?:(?:bool|float|half|int|uint|double|min16float)[1-4]?(?:x[1-4])?|void|(?:RW)?(?:Texture\w*|StructuredBuffer|ByteAddressBuffer|Buffer)|Sampler\w+|matrix)$/;
const keyword = /^(?:if|else|switch|case|default|break|continue|for|while|do|discard|return|struct|cbuffer|static|const|inout|out|in|nointerpolation|precise|groupshared|true|false|loop|branch|flatten|unroll|numthreads|typedef)$/;
const tokens = /\/\/.*|\/\*.*?(?:\*\/|$)|"(?:\\.|[^"\\])*"|#\w+|0x[\da-fA-F]+|\b(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[uUfF]?|[a-zA-Z_]\w*|[<>&]/g;

function highlight(text, targets, assembly, state) {
  if (state.block) {
    const end = text.indexOf("*/");
    if (end < 0) return '<span class="comment">' + escapeCode(text) + "</span>";
    state.block = false;
    return '<span class="comment">' + escapeCode(text.slice(0, end + 2)) + "</span>"
      + highlight(text.slice(end + 2), targets, assembly, state);
  }
  return text.replace(tokens, (token, offset) => {
    let kind = "";
    if (token.startsWith("/")) {
      state.block = token.startsWith("/*") && !token.endsWith("*/");
      kind = "comment";
    } else if (token[0] === '"') kind = "string";
    else if (/^[\d.]/.test(token)) kind = "number";
    else if (assembly) {
      if (!text.slice(0, offset).trim()) kind = token.startsWith("dcl_") ? "directive" : "keyword";
      else if (/^(?:r|o|t|u|s|v|cb|g)\d+$/.test(token)) kind = "type";
    } else if (token[0] === "#" || token.startsWith("SV_")) kind = "directive";
    else if (hlslType.test(token)) kind = "type";
    else if (keyword.test(token)) kind = "keyword";
    else if (targets.has(token)) {
      const {file, line} = targets.get(token);
      const css = file === 1 ? "type" : "call";
      return '<span class="jump ' + css + '" data-file="' + file + '" data-line="' + line
        + '" title="Jump to definition">' + escapeCode(token) + "</span>";
    } else if (/^\s*\(/.test(text.slice(offset + token.length))) kind = "call";
    const safe = escapeCode(token);
    return kind ? '<span class="' + kind + '">' + safe + "</span>" : safe;
  });
}

function renderLines(lines, previous, targets, assembly) {
  const rows = previous ? lineDiff(previous, lines)
    : lines.map((text, i) => ({text, line: i + 1, kind: ""}));
  const state = {};
  let added = 0, removed = 0;
  const html = rows.map(({text, line, kind}) => {
    const deleted = kind === "remove";
    added += Number(kind === "add");
    removed += Number(deleted);
    const prefix = deleted ? "−" : kind ? "+" : "";
    const link = deleted ? "" : ' data-line="' + line + '"';
    const highlighted = highlight(text, deleted ? new Map() : targets, assembly, deleted ? {} : state);
    return '<span class="line ' + kind + '"' + link + '><a tabindex="-1">'
      + prefix + line + "</a><span>" + highlighted + "</span></span>";
  }).join("");
  return {html, added, removed};
}

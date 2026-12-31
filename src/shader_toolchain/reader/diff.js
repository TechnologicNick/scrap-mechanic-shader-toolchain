"use strict";

const DIFF = -1;
let floatLaws = null;
function loadFloatLaws(data) { floatLaws = data; }
const verdicts = {
  "dxbc-exact": "Identical DXBC",
  "program-exact": "Identical program",
  proved: "Proved in model",
  conditional: "Conditional proof",
  "interface-changed": "Interface changed",
  "compile-error": "Compile error",
  unsupported: "Unsupported",
  inconclusive: "Inconclusive",
  unknown: "Solver unknown",
  unconfirmed: "Cross-check failed",
};

function unpack64(text) {
  return Uint8Array.from(atob(text), ch => ch.charCodeAt(0));
}

function hex(value, width = 8) {
  return value.toString(16).padStart(width, "0");
}

function instructionRows(side, mode) {
  const [offset, size] = side.chunks[side.program];
  const view = new DataView(side.bytes.buffer, offset, size);
  return side.offsets.map((start, i) => {
    const end = side.offsets[i + 1] ?? size / 4;
    const words = [];
    for (let j = start; j < end; j++) words.push(hex(view.getUint32(4 * j, true)));
    const raw = words.join(" ");
    const [decimal, exact = decimal] = side.listing[i] || [raw];
    const location = side.program + " · DWORD " + start;
    const text = mode === "words" ? raw : mode === "hex" ? exact : decimal;
    // The program length and version share the first line. Include the
    // length in the display so a size change never looks like a false hit.
    return {
      line: mode === "words" ? start : i + 1,
      key: i ? raw : side.program + raw,
      annotation: mode === "names" ? operandNames(side, decimal) : "",
      op: i ? view.getUint32(4 * start, true) & 2047 : -1,
      text: i || mode === "words" ? text : text + "  // " + side.program + " · " + size / 4 + " DWORDs",
      exact, raw, location, offset: start, end,
    };
  });
}

function byteRows(side, tag) {
  const [start, length] = tag ? side.chunks[tag] || [0, 0] : [0, side.bytes.length];
  const rows = [];
  for (let i = 0; i < length; i += 16) {
    const bytes = side.bytes.subarray(start + i, start + Math.min(i + 16, length));
    const key = Array.from(bytes, x => hex(x, 2)).join(" ");
    const ascii = Array.from(bytes, x => x >= 32 && x <= 126 ? String.fromCharCode(x) : ".").join("");
    rows.push({line: hex(i, 4), key, text: key.padEnd(47) + "  " + ascii,
      location: "File offset 0x" + hex(start + i)});
  }
  return rows;
}

// Align whole instructions by exact tokens first. In the gaps, align
// replacements by opcode. This second pass never decides equality.
function alignRows(left, right, field = "key") {
  const rows = [];
  const matches = lineDiff(left.map(v => v[field]), right.map(v => v[field]), 24000000);
  let i = 0, j = 0;
  let a = [], b = [];
  function flush() {
    if (a.length && b.length && field === "key" && a[0].op != null) {
      rows.push(...alignRows(a, b, "op"));
    } else {
      for (let k = 0; k < Math.max(a.length, b.length); k++) rows.push([a[k], b[k]]);
    }
    a = [];
    b = [];
  }
  for (const {kind} of matches) {
    if (kind === "remove") a.push(left[i++]);
    else if (kind === "add") b.push(right[j++]);
    else {
      flush();
      rows.push([left[i++], right[j++]]);
    }
  }
  flush();
  return rows;
}

function displayRows(left, right, mode, chunk) {
  if (mode === "container") {
    // At a fixed byte offset, never align away a changed padding byte.
    const a = byteRows(left, chunk), b = byteRows(right, chunk);
    return Array.from({length: Math.max(a.length, b.length)}, (_, i) => [a[i], b[i]]);
  }
  if (mode === "reflection") {
    const comments = s => s.reflection.map((text, i) => ({text, key: text, line: i + 1}));
    return alignRows(comments(left), comments(right));
  }
  const aligned = alignRows(instructionRows(left, mode), instructionRows(right, mode));
  for (const [a, b] of aligned) {
    if (!a || !b || a.key === b.key || a.text !== b.text) continue;
    // D3DDisassemble can round adjacent float bit patterns to the same
    // decimal. Reveal the differing bits even in the friendly listing.
    for (const item of [a, b]) {
      item.text = a.exact === b.exact ? item.raw : item.exact;
      item.location += " · identical printed text, showing exact bits";
    }
  }
  return aligned;
}

// Allocate a row to each physical instruction, including repeated identical
// instructions. The checker already established the alignment from tokens.
function registerRows(a, b, detail) {
  const {summary, edits} = detail;
  const left = instructionRows(a, "asm"), right = instructionRows(b, "asm");
  if (summary.kind === "guarded") {
    // Both fragments have the same number of instructions but their
    // encoded lengths can differ. The plain view includes the size word.
    left.shift();
    right.shift();
    for (const [index, lines] of [left, right].entries()) {
      const side = index ? "rebuilt" : "original";
      if (summary.temporaries[0] !== summary.temporaries[1]) {
        lines.find(row => row.op === 104).annotation = summary.temporaries[index] + " temporary registers";
      }
      for (const edit of edits) {
        const row = lines.find(line => line.offset === edit[side]);
        const mask = edit.guards.length ? " for all " + edit.rows.length + " mask combinations" : "";
        row.annotation = "Same " + edit.outputs.join(", ") + mask + " after " + edit.length +
          (edit.length === 1 ? " instruction" : " instructions");
      }
    }
  } else if (summary.kind === "self-copy") {
    // The program header records the increased length. Keep it in the
    // instruction view and show only the executable change in this view.
    left.shift();
    right.shift();
    const at = right.findIndex(row => row.offset === summary.rebuilt);
    const writer = right.find(row => row.offset === edits[0].producer);
    writer.annotation = "Last write of " + summary.component + " before the copy";
    right[at].annotation = "Read and write " + summary.component + "  ·  Value from DWORD " + writer.offset;
    left.splice(at, 0, undefined);
  } else if (summary.kind === "move") {
    const from = left.findIndex(row => row.offset === summary.original);
    const to = right.findIndex(row => row.offset === summary.rebuilt);
    const {writes} = edits[0];
    function annotate(line, other) {
      line.annotation = "Write " + writes.join(", ") + " here  ·  Same copy at DWORD " + other.offset;
    }
    annotate(left[from], right[to]);
    annotate(right[to], left[from]);
    // Pad the side without the MOV at each endpoint. Between the two
    // endpoints the relative order and bytes of all instructions agree.
    right.splice(from + Number(from > to), 0, undefined);
    left.splice(to + Number(to > from), 0, undefined);
  } else {
    const changes = new Map(edits.map(edit => [edit.original, edit]));
    for (const [i, row] of left.entries()) {
      const edit = changes.get(row.offset);
      if (!edit) continue;
      [row, right[i]].forEach((line, side) => {
        const lanes = pairs => pairs.map(pair => pair[side]).join(", ");
        line.annotation = [edit.reads.length && "Read " + lanes(edit.reads),
          edit.writes.length && "Write " + lanes(edit.writes)].filter(Boolean).join("  ·  ");
      });
    }
  }
  return left.map((row, i) => [row, right[i]]);
}

function registerSummary({summary, edits}) {
  if (summary.kind === "guarded") {
    const [a, b] = summary.temporaries;
    return "Same results for all " + summary.cases + " mask combinations" +
      (a === b ? "" : " · Temporary registers " + a + " → " + b);
  }
  if (summary.kind === "self-copy") return "One extra MOV copies " + summary.component + " to itself";
  if (summary.kind === "move") {
    const {original, rebuilt, crossed} = summary;
    return "FXC writes " + edits[0].writes.join(", ") + " " + crossed +
      (crossed === 1 ? " instruction" : " instructions") + (original < rebuilt ? " later" : " earlier") +
      " · No dependency changed";
  }
  return "Only temporary components differ · " + summary.registers.join(", ") + " · " +
    summary.instructions + (summary.instructions === 1 ? " instruction" : " instructions");
}

function registerDetail(data) {
  const {original, rebuilt, record} = data;
  if (!record.layout) return null;
  const a = checkContainer(original.bytes), b = checkContainer(rebuilt.bytes);
  return checkShaderLayout(a, b, readShaderPair(a, b, record, true), record.layout);
}

function changes(rows) {
  const starts = [];
  let previous = false;
  rows.forEach(([a, b], i) => {
    const different = a?.key !== b?.key;
    if (different && !previous) starts.push(i);
    previous = different;
  });
  return starts;
}

function expressionHTML(text) {
  // The only dynamic attribute here is an expression ID of our own making.
  return escapeCode(text).replace(/\$\w+(?:\.\w+)?|#x[\da-f]+|\b(?:e\d+|f_[\w.]+)\b/g, token => {
    if (token[0] === "#" || token[0] === "$") return '<span class="number">' + token + "</span>";
    if (token[0] === "f") return '<span class="call">' + token + "</span>";
    if (!diffGraph.locations.has(token)) return token;
    return '<a class="expression" tabindex="-1" href="#' + current.id + diffBase() + '/ssa/' + token
      + '" data-expression="' + token + '" title="Go to ' + token + '">' + token + "</a>";
  });
}

function markedPair(left, right, format = escapeCode) {
  const parts = s => s.match(/\s+|#x[\da-f]+|\$\w+(?:\.\w+)?|0x[\da-f]+|[+-]?\d+\.\d+(?:e[+-]?\d+)?|\w+|./gi) || [];
  const output = ["", ""];
  // Escape every token. Reflected names and the ASCII in byte dumps are
  // shader data, even when they happen to contain markup.
  for (const {kind, text} of lineDiff(parts(left), parts(right), 200000)) {
    const token = format(text);
    const html = kind && text.trim() ? "<mark>" + token + "</mark>" : token;
    if (kind !== "add") output[0] += html;
    if (kind !== "remove") output[1] += html;
  }
  return output;
}

function diffRow(pair, i, mode) {
  const [a, b] = pair;
  const changed = a?.key !== b?.key;
  const highlightAsm = mode === "asm" || mode === "hex" || mode === "names" || mode === "layout";
  const format = mode === "ssa" ? expressionHTML : escapeCode;
  const marked = changed && a && b ? markedPair(a.text, b.text, format) : null;
  const cells = pair.map((line, side) => {
    if (!line) return '<div class="blank"></div>';
    const html = marked ? marked[side] : highlightAsm
      ? highlight(line.text, null, true, {}) : format(line.text);
    const prefix = changed ? (side ? "+" : "−") : "";
    const css = changed ? (side ? "add" : "remove") : "";
    let number = prefix + line.line;
    if (line.offset !== undefined && diffData) {
      const key = (side ? "rebuilt/" : "original/") + line.offset;
      const label = key.replace("/", " DWORD ");
      const path = mode === "layout" ? diffPath() : diffBase();
      number = '<a class="word" href="#' + current.id + path + '/' + key + '" data-word="' + key
        + '" tabindex="-1" title="Link to ' + label + '">' + number + '</a>';
      if (diffGraph?.sites.has(key)) {
        const name = /^[vp]\d+$/.test(line.name) ? ' data-name="' + line.name + '"' : "";
        number = '<button class="traceHere" data-site="' + key + '" tabindex="-1"'
          + name
          + ' title="Trace SSA at ' + label + '" aria-label="Trace SSA at ' + label + '">↗</button>' + number;
      }
    }
    const annotation = line.annotation ? '<span class="operandNames">' + escapeCode(line.annotation) + '</span>' : "";
    return '<div class="' + css + '"><span class="gutter" title="'
      + escapeCode(line.location || "").replaceAll('"', "&quot;") + '">' + number
      + '</span><code>' + html + annotation + '</code>' + (line.source ? sourceButton(line.source) : "") + '</div>';
  });
  const kind = changed ? "changed" : b?.source ? "equal mapped" : "equal";
  return '<div class="diffRow ' + kind + '" data-index="' + i
    + '">' + cells.join("") + "</div>";
}

function diffHTML(rows, mode, fold) {
  const html = [];
  let i = 0;
  while (i < rows.length) {
    if (!fold || rows[i][0]?.key !== rows[i][1]?.key) {
      html.push(diffRow(rows[i], i, mode));
      i++;
      continue;
    }
    let end = i + 1;
    while (end < rows.length && rows[end][0]?.key === rows[end][1]?.key) end++;
    const first = i ? i + 3 : i;
    const last = end === rows.length ? end : end - 3;
    if (last > first + 1) {
      for (; i < first; i++) html.push(diffRow(rows[i], i, mode));
      html.push('<button class="gap" data-from="' + first + '" data-to="' + last
        + '">Show ' + (last - first) + ' unchanged lines</button>');
      i = last;
    }
    for (; i < end; i++) html.push(diffRow(rows[i], i, mode));
  }
  return html.join("");
}

let rawDiff, diffData, diffLines, starts, focusIndex, diffGraph, diffLayout;
let restoredView = false;
let foldExpressions = true, foldListings = false, foldLayout = true;
const loadingDiffs = new Set();

function diffError(message) {
  $("diffCode").textContent = message;
  $("status").textContent = "Comparison unavailable";
}

function diffBase() {
  return (restoredView ? "/diff/restored" : "/diff") + (packedView ? "/packed" : "");
}

function diffPath() {
  const mode = $("diffMode").value;
  return diffBase() + (mode === "asm" ? "" : "/" + mode);
}

function switchBackend(useOrder, packed = false) {
  restoredView = useOrder;
  packedView = packed && hasOutput(current, useOrder, true);
  if (!packedView && $("diffMode").value === "packing") $("diffMode").value = "container";
  $("validation").value = "";
  searchResults();
  history.pushState(null, "", "#" + current.id + diffPath());
  requestDiff(current);
}

function requestDiff(row) {
  setSearch(false);
  $("sourcePeek").hidden = true;
  $("layoutNotice").hidden = true;
  $("diffBar").hidden = $("diffHead").hidden = $("verdict").hidden = $("ssaNotice").hidden = true;
  $("diffCode").textContent = "Loading DXBC comparison…";
  $("status").textContent = "Checking the saved export";
  $("location").textContent = "";
  if (diffData?.record.selector === row.selector) {
    showDiff();
    return;
  }
  if (loadingDiffs.has(row.id)) return;
  loadingDiffs.add(row.id);
  const script = document.createElement("script");
  script.src = "_reader/diff/" + row.id + ".js";
  script.onload = () => script.remove();
  script.onerror = () => {
    script.remove();
    loadingDiffs.delete(row.id);
    if (tab === DIFF && current === row) {
      diffError("Cannot load this comparison. Keep the _reader/diff folder beside the other reader files.");
    }
  };
  document.head.append(script);
}

async function loadShaderDiff({id, gzip}) {
  try {
    if (tab !== DIFF || current.id !== id) return;
    if (typeof DecompressionStream === "undefined") {
      throw new Error("Open this page in a browser with gzip stream support.");
    }
    const stream = new Blob([unpack64(gzip)]).stream().pipeThrough(new DecompressionStream("gzip"));
    const data = await new Response(stream).json();
    if (tab !== DIFF || current.id !== id) return;
    if (data.record.selector !== current.selector) throw new Error("The selector does not match.");
    for (const side of [data.original, data.rebuilt, data.restored?.rebuilt]) {
      if (side) side.bytes = unpack64(side.binary);
    }
    rawDiff = data;
    showDiff();
  } catch (error) {
    if (tab === DIFF && current.id === id) diffError("Cannot open this comparison. " + error.message);
  } finally {
    loadingDiffs.delete(id);
  }
}

function showDiff() {
  $("backend").value = outputMode(restoredView, packedView);
  diffData = restoredView ? restoredSnapshot(rawDiff) : rawDiff;
  const {record, rebuilt} = diffData;
  diffLayout = null;
  try {
    diffLayout = registerDetail(diffData);
  } catch (error) {
    return diffError("Cannot verify the register changes. " + error.message);
  }
  diffGraph = diffData.query ? traceGraph(diffData.query) : null;
  const state = activeValidation(current);
  const status = verdicts[state];
  $("verdict").hidden = false;
  $("verdict").dataset.result = state;
  $("verdict").textContent = status + "  ·  Evidence ↗";
  $("status").textContent = record.dxbc_exact ? "Every byte matches"
    : record.chunks_exact ? "Chunk contents match · Container layout differs"
    : record.changed_chunks ? "Changed chunks · " + record.changed_chunks.join(", ") : status;
  if (!rebuilt) {
    $("diffCode").textContent = record.reason;
    return;
  }
  const captured = cacheEntry();
  packedCode = unpackShader(captured, rebuilt);
  $("packingMode").hidden = !packedView;
  if (packedView) {
    const r = captured.record;
    if (r.packed_matches_original !== current.packed[restoredView ? "restored" : "fxc"]) {
      return diffError("The cache record and index disagree.");
    }
    $("status").textContent = (r.packed_matches_original ? "Every packed byte matches. " : "") +
      packingDescription(r);
  }
  $("diffBar").hidden = $("diffHead").hidden = false;
  $("trace").hidden = !diffData.query;
  prepareSource();
  const {word, mode, expression, source, premise, glass, model, cases} = hashState();
  if (mode) $("diffMode").value = mode;
  if (!packedView && $("diffMode").value === "packing") $("diffMode").value = "container";
  $("ssaMode").disabled = !diffGraph?.sites.size;
  $("layoutMode").hidden = !diffLayout;
  if (($("ssaMode").disabled && $("diffMode").value === "ssa") ||
      (!diffLayout && $("diffMode").value === "layout")) {
    $("diffMode").value = "asm";
    if (!word) history.replaceState(null, "", "#" + current.id + diffPath());
  }
  renderDiff();
  if (glass && glassProbes.has(current.selector)) {
    if (!restoredView) jumpToWord("rebuilt", glassProbes.get(current.selector).offset, false);
    openGlass();
  }
  else if (word) jumpToWord(word.side, word.offset, false);
  else if (cases && diffLayout?.summary.kind === "guarded") showMaskCases();
  else if (model !== undefined) {
    const rows = modelDifferences(diffGraph, record);
    if (rows.some(row => !model || row.pair.index + 1 === model)) {
      showEvidence();
      showTrace("model", "", model);
    } else announce("No such model difference in this comparison.");
  }
  else if (premise) showPremise(premise);
  else if (source) findSource(source);
  else if (expression && $("diffMode").value === "ssa") jumpToExpression(expression, false);
}

function renderDiff(keepFocus = false) {
  const mode = $("diffMode").value;
  const ssa = mode === "ssa";
  const layout = mode === "layout";
  const packing = mode === "packing", bytes = packing || mode === "container";
  const before = packing ? diffData.rebuilt : diffData.original;
  const after = packedView ? packedCode : diffData.rebuilt;
  $("searchSide").querySelector('[value="original"]').textContent = packing ? "Before" : "Original";
  $("searchSide").querySelector('[value="rebuilt"]').textContent = packedView ? "Packed" : "Rebuilt";
  const chunk = $("chunk");
  chunk.hidden = !bytes;
  if (bytes) {
    const tags = new Set([...Object.keys(before.chunks), ...Object.keys(after.chunks)]);
    const changed = chunkChanges(before, after);
    const old = chunk.value;
    chunk.replaceChildren(new Option("Whole file", ""));
    for (const tag of tags) chunk.add(new Option(tag + (changed.includes(tag) ? "  Δ" : ""), tag));
    if (tags.has(old)) chunk.value = old;
  }
  $("ssaNotice").hidden = !ssa;
  $("context").ariaPressed = String(ssa ? foldExpressions : layout ? foldLayout : foldListings);
  $("layoutNotice").hidden = !diffLayout || !(layout || mode === "asm" || mode === "names");
  $("layoutText").textContent = diffLayout ? registerSummary(diffLayout) : "";
  if (!$("layoutNotice").hidden) {
    $("copyProducer").hidden = !layout || diffLayout.summary.kind !== "self-copy";
    $("showCases").hidden = diffLayout.summary.kind !== "guarded";
    $("layoutToggle").textContent = layout ? "Instructions" :
      diffLayout.summary.kind === "guarded" ? "Compare blocks" :
      diffLayout.summary.kind === "self-copy" ? "Inspect copy" :
      diffLayout.summary.kind === "move" ? "Inspect move" : "Compare lanes";
  }
  if (ssa) {
    diffLines = diffGraph.pairs ??= expressionRows(diffGraph, diffData);
    if (!diffGraph.locations) {
      diffGraph.locations = new Map();
      diffLines.forEach(([a, b], i) => {
        const id = (a || b).id;
        if (!diffGraph.locations.has(id)) diffGraph.locations.set(id, i);
      });
    }
  } else if (layout) {
    diffLines = registerRows(before, after, diffLayout);
  } else {
    diffLines = displayRows(before, after, bytes ? "container" : mode, chunk.value);
  }
  function count(stream, side) {
    if (bytes) return (chunk.value ? stream.chunks[chunk.value]?.[1] || 0 :
      stream.bytes.length).toLocaleString("en-US") + " bytes";
    if (ssa) return diffLines.filter(pair => pair[side]).length.toLocaleString("en-US") + " definitions";
    return (stream.offsets.length - 1).toLocaleString("en-US") + " instructions";
  }
  $("before").textContent = (packing ? "Before packing" : "Original DXBC") + " · " + count(before, 0);
  const result = packedView ? (restoredView ? "Packed ordered" : "Packed FXC") :
    diffData.record.operand_order ? "Restored order" :
    restoredView ? "Unchanged FXC" : "Recompiled HLSL";
  $("after").textContent = result + " · " + count(after, 1);
  attachSource(mode);
  starts = changes(diffLines);
  focusIndex = keepFocus && focusIndex < starts.length ? focusIndex : -1;
  $("context").disabled = $("next").disabled = $("previous").disabled = !starts.length;
  const code = $("diffCode");
  code.innerHTML = diffHTML(diffLines, mode, starts.length && $("context").ariaPressed === "true");
  if (!diffLines.length) code.textContent = "No entries in this view.";
  let minus = 0, plus = 0;
  for (const [a, b] of diffLines) {
    if (a?.key !== b?.key) {
      if (a) minus++;
      if (b) plus++;
    }
  }
  $("location").textContent = starts.length ? "−" + minus + "   +" + plus
    : ssa ? "Expressions aligned" : bytes ? "Identical bytes"
    : mode === "reflection" ? "Identical listing" : "Identical program";
  $("hunk").textContent = starts.length ? starts.length + (starts.length === 1 ? " change" : " changes") : "No changes";
  code.scrollTo(0, 0);
  if (!$("sourcePeek").hidden) displayLocation(null);
  if (focusIndex >= 0) gotoChange(0);
  else if (layout) gotoChange(1);
  if (!$("diffSearch").hidden) refreshMatches();
}

function gotoChange(direction) {
  if (!starts?.length || $("diffBar").hidden) return;
  if (focusIndex < 0 && direction < 0) focusIndex = 0;
  focusIndex = (focusIndex + direction + starts.length) % starts.length;
  focusRow(starts[focusIndex]);
  $("hunk").textContent = (focusIndex + 1) + " / " + starts.length;
}

function focusRow(index, rebuilt = false) {
  for (const gap of $("diffCode").querySelectorAll(".gap")) {
    if (Number(gap.dataset.from) <= index && index < Number(gap.dataset.to)) gap.click();
  }
  const target = $("diffCode").querySelector('[data-index="' + index + '"]');
  for (const cell of $("diffCode").querySelectorAll(".hit")) cell.classList.remove("hit");
  $("diffCode").querySelector(".focus")?.classList.remove("focus", "preferRebuilt");
  target.classList.add("focus");
  target.classList.toggle("preferRebuilt", rebuilt);
  if (!$("sourcePeek").hidden) displayLocation(diffLines[index][1]?.source);
  const cell = target.children[Number(rebuilt)];
  const visible = cell.getClientRects().length && !cell.classList.contains("blank");
  (visible ? cell : target).scrollIntoView({block: "center", inline: "nearest"});
}

// Search the aligned data, including lines currently folded out of the DOM.
// Each aligned row is one hit even if the same token occurs on both sides.
function searchRows(rows, text, side) {
  const phrase = text.trim().toLowerCase();
  if (!phrase) return [];
  const address = phrase.match(/^@(\d+)$/);
  const matches = [];
  rows.forEach((pair, index) => {
    const cells = [];
    pair.forEach((line, column) => {
      if (!line || (side === "original" && column) || (side === "rebuilt" && !column)) return;
      const found = side === "source" ? column === 1 && sourceMatches(line.source, phrase) : address
        ? line.offset <= Number(address[1]) && Number(address[1]) < line.end
        : line.text.toLowerCase().includes(phrase) || line.annotation?.toLowerCase().includes(phrase);
      if (found) cells.push(column);
    });
    if (cells.length) matches.push({index, cells});
  });
  return matches;
}

let searchMatches = [], selectedMatch;

function setSearch(open) {
  $("diffSearch").hidden = !open;
  $("findDiff").ariaPressed = String(open);
  if (open) {
    refreshMatches();
    $("needle").focus();
    $("needle").select();
  } else {
    for (const cell of $("diffCode").querySelectorAll(".hit")) cell.classList.remove("hit");
    searchMatches = [];
  }
}

function refreshMatches() {
  const query = $("needle").value;
  if (/^@\d+$/.test(query.trim()) && ["reflection", "container", "packing"].includes($("diffMode").value)) {
    $("diffMode").value = "asm";
    renderDiff();
    return;
  }
  searchMatches = searchRows(diffLines, query, $("searchSide").value);
  selectedMatch = 0;
  $("findPrevious").disabled = $("findNext").disabled = searchMatches.length < 2;
  $("hits").textContent = query.trim() ? "0 hits" : "";
  for (const cell of $("diffCode").querySelectorAll(".hit")) cell.classList.remove("hit");
  gotoMatch(0);
}

function gotoMatch(step) {
  const count = searchMatches.length;
  if (!count) return;
  selectedMatch = (selectedMatch + step + count) % count;
  const {index, cells} = searchMatches[selectedMatch];
  if ($("searchSide").value === "source") setSource(true, index);
  else focusRow(index, cells[0] === 1);
  focusIndex = starts.findLastIndex(i => i <= index);
  const row = $("diffCode").querySelector(".focus");
  for (const column of cells) row.children[column].classList.add("hit");
  $("hits").textContent = (selectedMatch + 1) + " / " + count;
}

function jumpToExpression(id, remember = true) {
  const index = diffGraph.locations.get(id);
  if (index === undefined) return;
  const hash = "#" + current.id + diffBase() + "/ssa/" + id;
  if (remember && location.hash !== hash) history.pushState(null, "", hash);
  focusIndex = starts.findLastIndex(i => i <= index);
  focusRow(index);
  $("diffCode").focus({preventScroll: true});
  $("hunk").textContent = "Value " + id;
}

function jumpToWord(side, offset, remember = true) {
  $("evidence").close();
  if (!["asm", "names", "hex", "words", "layout"].includes($("diffMode").value)) {
    $("diffMode").value = "asm";
    renderDiff();
  }
  const position = diffLines.findIndex(pair => pair[side === "original" ? 0 : 1]?.offset === offset);
  if (position < 0) return;
  const path = $("diffMode").value === "layout" ? diffPath() : diffBase();
  const hash = "#" + current.id + path + "/" + side + "/" + offset;
  if (remember && location.hash !== hash) {
    history.pushState(null, "", hash);
  }
  focusIndex = starts.findLastIndex(i => i <= position);
  focusRow(position, side === "rebuilt");
  $("diffCode").focus({preventScroll: true});
  $("hunk").textContent = side + " · DWORD " + offset;
}

function explainLaw(name) {
  if (name.startsWith("symmetric-")) {
    const op = name.slice(10);
    const args = op === "mad" ? "the two factors" : "the operands";
    return "Swapping " + args + " of " + op + " leaves all result bits unchanged.";
  }
  return name;
}

function downloadFile(label, suffix, bytes) {
  const link = document.createElement("a");
  link.textContent = label + " ↓";
  link.download = current.id + "-" + suffix;
  link.href = URL.createObjectURL(new Blob([bytes], {type: "application/octet-stream"}));
  $("downloads").append(link);
}

function clearDownloads() {
  for (const link of $("downloads").querySelectorAll("[download]")) URL.revokeObjectURL(link.href);
  $("downloads").replaceChildren();
}

function showFloatLaws(r, add) {
  if (!floatLaws || r.status !== "conditional") return;
  const {lemmas, policy} = floatLaws;
  const used = new Set();
  function include(op) {
    if (used.has(op)) return;
    used.add(op);
    for (const dep of lemmas[op].requires) include(dep);
  }
  const remaining = [];
  for (const law of r.assumptions) {
    const op = law.slice(10);
    if (law.startsWith("symmetric-") && Object.hasOwn(lemmas, op)) include(op);
    else remaining.push(law);
  }
  if (!used.size) return;
  const detail = add("details", "");
  add("summary", "Reference FP32 proofs · " + (remaining.length
    ? remaining.length + " assumptions remain" : "all listed assumptions covered"), detail);
  add("p", policy, detail);
  add("p", "These proofs use one specific arithmetic policy. Direct3D allows other NaN encodings and zero tie rules.", detail);
  if (remaining.length) add("p", "Still required · " + remaining.join(", "), detail);
  const list = add("ul", "", detail);
  for (const op of Object.keys(lemmas).filter(k => used.has(k))) {
    const item = add("li", "", list);
    const link = add("a", op + ".smt2 ↓", item);
    link.href = "fp32/" + op + ".smt2";
    link.download = op + ".smt2";
    const proof = lemmas[op];
    let text = " · " + proof.solver + " proof";
    if (proof.cross_check) {
      text += " · " + proof.cross_check.solver + (proof.cross_check.checked ? " proof checked" : " UNSAT");
    }
    if (proof.requires.length) text += " · Uses " + proof.requires.join(" and ");
    item.append(text);
  }
}

function orderEvidence(add) {
  const raw = rawDiff, final = raw.record.restored;
  if (!final) return;
  const plan = final.operand_order;
  add("h3", "Operand order");
  add("p", "Raw FXC · " + verdicts[raw.record.status] + ". Restored order · " + verdicts[final.status] + ".");
  add("p", "The optional compiler pass reorders the first two sources in the indicated lanes. " +
    "The ordered proof compares the resulting binary with the game shader. Plain FXC keeps its own result.");
  const change = add("button", restoredView ? "View raw FXC ↗" : "View restored order ↗");
  change.className = "inspect";
  change.onclick = () => {
    $("evidence").close();
    switchBackend(!restoredView);
  };
  const edits = add("details", "");
  edits.className = "orderEdits";
  add("summary", plan.swaps.length + " reordered instructions · " + plan.splits + " vector splits", edits);
  edits.ontoggle = () => {
    if (!edits.open || edits.children.length > 1) return;
    const old = raw.rebuilt, fresh = raw.restored.rebuilt;
    const offsets = new Map(old.offsets.map((v, i) => [v, i]));
    let extra = 0;
    function operation(label, stream, index, useOrder) {
      const offset = stream.offsets[index];
      const row = add("div", "", edits);
      const b = add("button", label + " · " + offset, row);
      b.title = "View instruction at DWORD " + offset;
      b.className = "inspect";
      b.onclick = () => {
        $("evidence").close();
        if (restoredView !== useOrder) switchBackend(useOrder);
        jumpToWord("rebuilt", offset);
      };
      add("code", stream.listing[index]?.at(-1)?.trim() || "Listing unavailable", row);
    }
    for (const [offset, mask] of plan.swaps) {
      const index = offsets.get(offset), after = index + extra;
      const size = old.offsets[index + 1] - offset;
      const changed = fresh.offsets[after + 1] - fresh.offsets[after];
      const lanes = [..."xyzw"].filter((_, bit) => mask & (1 << bit)).join("");
      const read = new DataView(fresh.bytes.buffer, fresh.bytes.byteOffset, fresh.bytes.byteLength);
      const at = fresh.chunks[fresh.program][0] + (fresh.offsets[after] + 1) * 4;
      const full = new DataView(old.bytes.buffer, old.bytes.byteOffset, old.bytes.byteLength)
        .getUint32(old.chunks[old.program][0] + (offset + 1) * 4, true) >>> 4 & 15;
      const split = size === changed && (read.getUint32(at, true) >>> 4 & 15) !== full;
      add("h4", "Swap ." + lanes + (split ? " · split write" : ""), edits);
      operation("FXC", old, index, false);
      operation("Ordered", fresh, after, true);
      if (split) {
        operation("Ordered", fresh, after + 1, true);
        ++extra;
      }
    }
  };
}

function replaySnapshot(raw, input = raw.input, sourceHash = raw.record.source_sha256) {
  const record = {...raw.record, source_sha256: sourceHash};
  const snapshot = {
    record, input, query: raw.query, original: {binary: raw.original.binary},
    rebuilt: {binary: raw.rebuilt.binary},
  };
  if (raw.restored) {
    record.restored = {...record.restored, source_sha256: sourceHash};
    snapshot.restored = {
      rebuilt: {binary: raw.restored.rebuilt.binary}, query: raw.restored.query,
    };
  }
  if (raw.packing) snapshot.packing = raw.packing;
  if (floatLaws && record.status === "conditional") snapshot.fp32 = floatLaws;
  return snapshot;
}

function sharedEvidence(add) {
  const row = current, raw = rawDiff;
  if (!row.sharedInput) return;
  const box = add("details", "");
  box.className = "sharedProof";
  add("summary", "Shared HLSL · same FXC output", box);
  add("p", "FXC compiled the shared entry point with this variant’s defines and produced the same bytes as the standalone HLSL. Both inputs use the same binary proof.", box);
  const controls = add("div", "", box);
  function save(label, suffix, contents) {
    const button = add("button", label + " ↓", controls);
    button.className = "inspect";
    button.onclick = () => {
      const link = document.createElement("a");
      link.download = row.id + "-shared-" + suffix;
      link.href = URL.createObjectURL(new Blob([contents()]));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
  }
  // Only offer the alternative input when the exact text reconstructed
  // from the shared tabs is the one that FXC checked at export time.
  verifyDisplayedInputs(moduleData, row, raw).then(text => {
    if (!box.isConnected) return;
    save("Shared FXC input", "input.hlsl", () => text);
    save("Shared replay bundle", "evidence.json",
      () => JSON.stringify(replaySnapshot(raw, text, row.sharedInput)));
  }).catch(error => {
    controls.textContent = error.message;
    controls.className = "openCheck";
  });
  add("pre", "Shared FXC input SHA-256\n" + row.sharedInput, box);
  add("pre", "uv run --extra cvc5 sm-shaders replay " + row.id +
    "-shared-evidence.json --cvc5 --corpus output", box);
}

function maskEvidence(add) {
  const root = add("section", "");
  root.id = "maskCases";
  add("h4", "Values computed by both programs", root);
  add("p", "Each block starts with the same arbitrary input words. The reader checks every output " +
    "and every temporary that a later instruction could read before overwriting it.", root);
  for (const edit of diffLayout.edits) {
    const {guards, conditions, outputs, rows} = edit;
    const box = add("article", "", root);
    if (guards.length) {
      const labels = guards.map((k, i) => conditions[i] ?
        k + " = (" + conditions[i].input + " == " + conditions[i].value + ")" : k);
      const comparisons = add("div", "", box);
      comparisons.className = "maskTests";
      for (const label of labels) add("code", label, comparisons);
      add("p", "IEQ produces a full 32-bit mask. True sets every bit and false clears every bit.", box);
      const table = add("table", "", box);
      table.setAttribute("aria-label", "Input masks and matching output words");
      const header = table.createTHead().insertRow();
      for (const [names, role] of [[guards, "in"], [outputs, "out"]]) {
        for (const k of names) {
          const th = add("th", k + " " + role, header);
          th.scope = "col";
          th.className = role;
        }
      }
      const body = table.createTBody();
      for (const {bits, values, conflict} of rows) {
        const tr = body.insertRow();
        if (conflict) tr.className = "conflict";
        for (const bit of bits) add("td", bit ? "true" : "false", tr).className = "in";
        for (const v of values) {
          const label = v.replace(/^neg\(([rvo]\d+\.[xyzw])\)$/, "−$1");
          add("td", label, tr).className = "out";
        }
      }
      if (rows.some(row => row.conflict)) {
        add("p", "Dimmed rows would require the same input to equal two different constants. " +
          "The checker includes them anyway.", box);
      }
    } else {
      add("p", "No mask needed. Both instruction sequences compute the same words.", box);
      add("pre", outputs.map((k, i) => k + " = " + rows[0].values[i]).join("\n"), box);
    }
    const links = add("div", "", box);
    links.className = "packingLinks";
    function link(name, side, at) {
      const b = add("button", name + " · DWORD " + at + " ↗", links);
      b.className = "inspect";
      b.onclick = () => jumpToWord(side, at);
    }
    if (guards.length) link("Test", "original", edit.comparison);
    link("Original", "original", edit.original);
    link("FXC", "rebuilt", edit.rebuilt);
  }
  add("p", "The table keeps multiplication and negation symbolic. The SSA proof below checks the whole shader.", root);
}

function showMaskCases() {
  showEvidence();
  $("maskCases").scrollIntoView({block: "start"});
}

function showEvidence() {
  const {record: r, original, rebuilt, query, input} = diffData;
  const panel = $("proofInfo");
  $("evidenceTitle").textContent = "Validation evidence";
  $("evidence").classList.remove("tracing");
  panel.replaceChildren();
  function add(tag, text, parent = panel) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }
  const state = activeValidation(current);
  add("strong", verdicts[state]).dataset.result = state;
  const canReplay = rebuilt && ["dxbc-exact", "program-exact", "proved", "conditional"].includes(r.status);
  if (canReplay) {
    const check = add("button", r.program_exact ? "Compare bytes locally ↗" : "Check proof locally ↗");
    check.className = "inspect checkHere";
    check.onclick = () => showLocalCheck();
  }
  if (modelDifferences(diffGraph, r).length) {
    const trace = add("button", "Trace differing words ↗");
    trace.className = "inspect checkHere";
    trace.onclick = () => showTrace("model");
  }
  add("p", r.source_name + " · " + r.entry_point + " · " + r.profile + " · " + r.compiler_flags);
  if (canReplay) sharedEvidence(add);
  packingEvidence(add);
  if (glassProbes.has(current.selector)) {
    const glass = add("button", "Inspect glass alpha on devices ↗");
    glass.className = "inspect";
    glass.onclick = openGlass;
  }
  orderEvidence(add);
  if (cacheEntry()) add("h3", "Before packing · " + verdicts[r.status]);
  if (r.dxbc_exact) add("p", (r.operand_order ? "The restored output" : "FXC") +
    " produced the same bytes across the entire DXBC file.");
  else if (r.status === "program-exact") {
    add("p", "The executable token stream and runtime interface match. The container differs.");
  } else if (r.status === "interface-changed") {
    add("p", "The runtime interface changed. " + r.abi_differences.join(", "));
  } else if (r.reason) add("pre", r.reason);
  if (r.changed_chunks?.length) add("p", "Changed chunks · " + r.changed_chunks.join(", "));
  if (diffLayout) {
    add("h3", registerSummary(diffLayout));
    if (diffLayout.summary.kind === "guarded") {
      maskEvidence(add);
    } else if (diffLayout.summary.kind === "self-copy") {
      add("p", "Every other instruction matches byte for byte. The MOV has no modifiers. The program length, " +
        "instruction count and MOV count account for the extra copy. Show writer jumps to its source value.");
    } else if (diffLayout.summary.kind === "move") {
      add("p", "The same MOV crossed independent instructions. None reads or writes its destination or overwrites its source.");
    } else {
      add("p", "The instructions use the same operations in the same order. For each read, the offline checker traced " +
        "the paired components to their writes on every path, including loop iterations.");
    }
    const inspect = add("button", "Inspect register changes ↗");
    inspect.className = "inspect";
    inspect.onclick = () => {
      $("evidence").close();
      $("diffMode").value = "layout";
      $("diffMode").onchange();
    };
  }
  if (query) {
    add("h3", r.solver + " · " + r.logic + " · " + r.solver_result.toUpperCase());
    if (r.exact_bitfields) add("p", "This proof expands bit field operations into exact 32-bit shifts and masks.");
    if (r.cross_check?.checked) {
      const second = r.cross_check;
      add("p", second.solver + " independently proved the same query unsatisfiable and checked " +
        second.proof_nodes.toLocaleString("en-US") + " proof nodes.");
      if (second.verified_bindings) add("p", "Both parses produced identical assertions for " +
        second.verified_bindings + " SSA bindings.");
    }
    add("p", r.solver_result === "unsat"
      ? "No input or loop state violates the obligations in this model. The solver returned a refutation."
      : "This check did not establish equivalence. A model of the abstraction can differ from GPU behavior.");
    add("p", "Inputs are arbitrary 32-bit words. Both programs share deterministic operations for floating-point math and resource access. Matched memory and quad operations receive the same arbitrary replies after checking their operands and guards.");
    const stats = add("dl", "");
    for (const [label, value] of [
      ["SSA values", r.ssa_values], ["Obligations", r.obligations], ["Output lanes", r.output_lanes],
      ["Loops", r.loops], ["Invariants", r.invariants], ["Memory events", r.memory_events],
      ["Quad operations", r.quad_calls],
    ]) {
      add("dt", label, stats);
      add("dd", value.toLocaleString("en-US"), stats);
    }
    if (r.loops) add("p", "Loop invariants are checked at entry and across a step from arbitrary related states.");
    if (r.assumptions.length) {
      add("h3", "Required assumptions");
      const list = add("ul", "");
      for (const item of r.assumptions) {
        const row = add("li", explainLaw(item), list);
        const op = item.slice(10);
        if (item.startsWith("symmetric-") && query.includes("; symmetry of " + op + " at ")) {
          const n = r.symmetry_instances?.[op];
          if (n) row.append(" " + n.toLocaleString("en-US") + (n === 1 ? " equation." : " equations."));
          const button = add("button", "Trace " + op + " ↗", row);
          button.className = "inspect";
          button.onclick = () => showTrace(op);
        }
      }
      if (r.assumptions.some(x => x.startsWith("symmetric-"))) {
        add("p", "NaN payloads, signed zero and hardware-specific arithmetic can make operand order matter.");
      }
      showFloatLaws(r, add);
      if (deviceProbes && r.status === "conditional") {
        const ops = r.assumptions.map(x => x.slice(10)).filter(k => Object.hasOwn(deviceProbes.probes, k));
        if (ops.length) {
          const box = add("details", "");
          box.className = "probeDetails";
          add("summary", "Tested on devices · synthetic " + ops.join(", "), box);
          renderDeviceProbes(add("div", "", box), ops);
          const link = add("a", "Download probe evidence ZIP ↓", box);
          link.href = "fp32-probes.zip";
          link.download = "fp32-probes.zip";
        }
      }
    }
    if (r.countermodel) {
      add("h3", "Countermodel in the abstraction");
      if (diffData.witness) {
        add("p", "After the general search timed out, Z3 checked a concrete assignment. The witness defines each free word and operation, keeping every assertion from the shader query. A solver should return SAT.");
      }
      const {differences, ...model} = r.countermodel;
      add("pre", JSON.stringify(model, null, 2));
      if (differences?.length) {
        const words = add("details", "");
        add("summary", "Differing definitions and words", words);
        add("pre", JSON.stringify(differences, null, 2), words);
      }
    }
    const goals = add("details", "");
    add("summary", "Inspect obligations", goals);
    const inspect = add("button", "Trace SSA definitions ↗", goals);
    inspect.className = "inspect";
    inspect.onclick = () => showTrace();
    add("pre", query.split("\n").filter(line => line.startsWith("  (distinct ")).join("\n"), goals);
  }
  if (rebuilt && fxLocations.size) {
    const map = add("details", "");
    add("summary", "FXC source locations · " + fxLocations.size.toLocaleString("en-US") + " instructions", map);
    add("p", "FXC compiled the same input again with debug information. Each release instruction matched its debug tokens in order. Optimized instructions can combine several HLSL lines.", map);
    const extra = diffData.sourceMap.extraNops;
    if (extra) add("p", "Ignored " + extra + " extra debug breakpoint NOPs.", map);
    add("p", "Locations describe the recompiled program only. Shared links find identical, unique lines in the active code. Neither is used by the proof.", map);
  }
  const hashes = add("details", "");
  add("summary", "SHA-256 fingerprints", hashes);
  for (const [key, name] of [["source", "FXC input"], ["original", "Original"], ["rebuilt", "Rebuilt"], ["query", "SMT-LIB"]]) {
    const value = r[key + "_sha256"];
    if (value) add("pre", name + "\n" + value, hashes);
  }
  add("p", "This evidence describes the files when the library was exported. Recompile after editing.");
  if (canReplay) {
    const instructions = add("details", "");
    add("summary", "Recompile and verify the replay bundle", instructions);
    add("p", "Run from the toolchain directory with the downloaded file. Use --corpus to check the original shader against your own cache.", instructions);
    add("pre", "uv run --extra cvc5 sm-shaders replay " + current.id + "-evidence.json --cvc5 --corpus output", instructions);
  }
  if ($("evidence").open) {
    panel.scrollTop = 0;
    return;
  }
  clearDownloads();
  if (canReplay) downloadFile("Replay bundle", "evidence.json", JSON.stringify(replaySnapshot(rawDiff)));
  const prefix = r.operand_order ? "restored-" : "";
  if (query) downloadFile("SMT-LIB", prefix + "query.smt2", query);
  if (diffData.witness) downloadFile("Witness", "witness.smt2", diffData.witness);
  downloadFile("Result", prefix + "result.json", JSON.stringify(r, null, 2) + "\n");
  if (diffLayout) downloadFile("Register changes", prefix + "layout.json", JSON.stringify({
    original_sha256: r.original_sha256, rebuilt_sha256: r.rebuilt_sha256,
    offsets: "program DWORDs", ...diffLayout,
  }, null, 2) + "\n");
  downloadFile("FXC input", "input.hlsl", input);
  if (rebuilt && fxLocations.size) {
    downloadFile("FXC lines", prefix + "lines.json", JSON.stringify({
      files: fileList(current), rebuilt_sha256: r.rebuilt_sha256,
      fields: ["program_dword", "file_index", "line", "optional_register_note"],
      ...diffData.sourceMap,
    }));
  }
  downloadFile("Original", "original.dxbc", original.bytes);
  if (rebuilt) downloadFile("Rebuilt", "rebuilt.dxbc", rawDiff.rebuilt.bytes);
  if (cacheEntry()) downloadFile("Packed", restoredView ? "packed-ordered.dxbc" : "packed-fxc.dxbc", packedCode.bytes);
  if (rawDiff.restored) {
    const plan = rawDiff.record.restored.operand_order;
    downloadFile("Restored", "restored.dxbc", rawDiff.restored.rebuilt.bytes);
    downloadFile("Swap plan", "order.json", JSON.stringify(plan, null, 2) + "\n");
  }
  const all = add("a", "All results ↗", $("downloads"));
  all.href = "proofs.json";
  all.target = "_blank";
  all.rel = "noopener";
  $("evidence").showModal();
  panel.scrollTop = 0;
}

function initDiff() {
  initSource();
  $("backend").onchange = () => {
    const output = $("backend").value;
    switchBackend(output.endsWith("restored"), output.startsWith("packed"));
  };
  $("evidence").onclose = () => {
    // The close event is queued. A hash change can already have opened
    // another evidence dialog with its own set of downloads.
    if (!$("evidence").open) {
      clearDownloads();
      if (/\/layout\/cases$/i.test(location.hash)) {
        history.replaceState(null, "", location.hash.replace(/\/cases$/i, ""));
      }
    }
  };
  $("closeEvidence").onclick = () => $("evidence").close();
  $("verdict").onclick = showEvidence;
  $("trace").onclick = () => {
    showEvidence();
    showTrace(modelDifferences(diffGraph, diffData.record).length ? "model" : "goals");
  };
  $("previous").onclick = () => gotoChange(-1);
  $("next").onclick = () => gotoChange(1);
  $("context").onclick = () => {
    if ($("diffMode").value === "ssa") foldExpressions = !foldExpressions;
    else if ($("diffMode").value === "layout") foldLayout = !foldLayout;
    else foldListings = !foldListings;
    renderDiff(true);
  };
  $("unified").onclick = () => {
    $("unified").ariaPressed = String($("delta").classList.toggle("unified"));
    if (focusIndex >= 0) gotoChange(0);
  };
  $("diffMode").onchange = () => {
    history.replaceState(null, "", "#" + current.id + diffPath());
    renderDiff();
  };
  $("layoutToggle").onclick = () => {
    $("diffMode").value = $("diffMode").value === "layout" ? "asm" : "layout";
    $("diffMode").onchange();
  };
  $("copyProducer").onclick = () => jumpToWord("rebuilt", diffLayout.edits[0].producer);
  $("showCases").onclick = () => {
    if ($("diffMode").value !== "layout") {
      $("diffMode").value = "layout";
      renderDiff();
    }
    const hash = "#" + current.id + diffPath() + "/cases";
    if (location.hash !== hash) history.pushState(null, "", hash);
    showMaskCases();
  };
  $("chunk").onchange = () => renderDiff();
  $("findDiff").onclick = () => setSearch($("diffSearch").hidden);
  $("needle").oninput = $("searchSide").onchange = refreshMatches;
  $("needle").onkeydown = event => {
    if (event.key === "Enter") {
      event.preventDefault();
      gotoMatch(event.shiftKey ? -1 : 1);
    }
  };
  $("findPrevious").onclick = () => gotoMatch(-1);
  $("findNext").onclick = () => gotoMatch(1);
  $("findClose").onclick = () => {
    setSearch(false);
    $("diffCode").focus({preventScroll: true});
  };
  $("diffCode").onpointerdown = () => document.body.classList.remove("browsing");
  $("diffCode").onclick = e => {
    if (e.target.closest(".sourceAt")) {
      setSource(true, Number(e.target.closest(".diffRow").dataset.index));
      return;
    }
    const trace = e.target.closest(".traceHere");
    if (trace) {
      showEvidence();
      showTrace("", trace.dataset.site, trace.dataset.name);
      return;
    }
    const link = e.target.closest(".word, .expression");
    if (link && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      if (link.dataset.expression) return jumpToExpression(link.dataset.expression);
      const [side, offset] = link.dataset.word.split("/");
      jumpToWord(side, Number(offset));
      return;
    }
    const gap = e.target.closest(".gap");
    if (!gap) return;
    let html = "";
    for (let i = Number(gap.dataset.from); i < Number(gap.dataset.to); ++i) {
      html += diffRow(diffLines[i], i, $("diffMode").value);
    }
    gap.outerHTML = html;
  };
}

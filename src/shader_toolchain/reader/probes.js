"use strict";

let deviceProbes = null;
function loadDeviceProbes(data) { deviceProbes = data; }

function describeWord(word) {
  const view = new DataView(new ArrayBuffer(4));
  view.setUint32(0, word);
  const number = view.getFloat32(0);
  const label = number === 0 ? (word === 0 ? "+0" : "−0") :
    Number.isFinite(number) ? String(+number.toPrecision(5)) : String(number);
  return "0x" + word.toString(16).padStart(8, "0") + "  " + label;
}

// The two labeled selects offer keyboard access to the same grid.
function pairGrid(panel, row, inputs, index, select) {
  const [a, b] = row.words, n = inputs.length;
  const start = index - index % (n * n);
  const grid = traceElement(panel, "div", "", "pairGrid");
  grid.setAttribute("aria-hidden", "true");
  grid.style.gridTemplateColumns = "repeat(" + n + ",1fr)";
  const labels = inputs.map(x => describeWord(Number(x)));
  let different = 0;
  for (let i = 0; i < n * n; ++i) {
    const at = i + start, match = a[at] === b[at];
    if (!match) ++different;
    const tile = traceElement(grid, "span", "", match ? "matches" : "differs");
    tile.classList.toggle("picked", at === index);
    tile.title = "x = " + labels[i % n] + "\ny = " + labels[Math.floor(i / n)] +
      "\n" + (match ? "Same bits" : "Different bits");
    tile.onclick = () => select(at);
  }
  const text = different + " / " + (n * n) + " different" + (row.cases > n * n ? " for this addend" : "");
  traceElement(panel, "p", text, "pairCount");
}

// Display actual captured words. The reader never emulates the device
// arithmetic or treats the measured values as proof premises.
function renderDeviceProbes(root, ops = Object.keys(deviceProbes.probes)) {
  const {devices, input_words: inputs} = deviceProbes;
  root.replaceChildren();
  root.className = "probeBoard";
  const count = v => v.toLocaleString("en-US");
  const add = traceElement;
  add(root, "p", "Each pair of compute shaders differs by one operand swap. " +
    "A mismatch disproves bit symmetry for that device. A game shader may never reach these inputs. " +
    "A match alone cannot prove a rule.");
  const tabs = add(root, "div", "", "probeOps");
  const form = add(root, "div", "", "probeInputs");
  const fields = ["x", "y", "c"].map((name, i) => {
    const label = add(form, "label", name + (i === 2 ? " · addend" : ""));
    const select = add(label, "select");
    select.setAttribute("aria-label", "Probe input " + name);
    inputs.forEach((value, j) => select.add(new Option(describeWord(Number(value)), j)));
    select.onchange = show;
    return select;
  });
  const panels = add(root, "div", "", "probeResults");
  panels.setAttribute("aria-live", "polite");
  add(root, "p", "Select a cell to inspect a pair. Columns follow x, rows follow y, in the order shown above. " +
    "Orange marks different results. The outlined cell is selected.", "gridHint");
  const n = inputs.length;
  let op;

  function select(index) {
    for (const field of fields) {
      field.selectedIndex = index % n;
      index = Math.floor(index / n);
    }
    show();
  }
  function show() {
    const [x, y, z] = fields.map(field => field.selectedIndex);
    const index = x + n * y + (op === "mad" ? n * n * z : 0);
    panels.replaceChildren();
    for (const [device, {adapter, operations}] of Object.entries(devices)) {
      const row = operations[op];
      const [a, b] = row.words.map(column => column[index]);
      const panel = add(panels, "section");
      add(panel, "h4", device === "warp" ? "WARP · " + adapter : adapter);
      const same = a === b;
      add(panel, "span", same ? "Same bits" : "Different bits", same ? "closedCheck" : "openCheck");
      for (const [args, result] of [["x, y", a], ["y, x", b]]) {
        const line = add(panel, "div", "", "probePair");
        add(line, "code", op + "(" + args + (op === "mad" ? ", c" : "") + ")");
        add(line, "code", describeWord(result));
      }
      if (op === "mad") add(panel, "p", count(row.differing) + " of " + count(row.cases) +
        " triples differ across all addends.");
      if (root.id === "probeTable") pairGrid(panel, row, inputs, index, select);
      else if (op !== "mad") add(panel, "p", count(row.differing) + " of " + count(row.cases) + " pairs differ.");
      if (row.differing) {
        const examples = add(panel, "div", "", "probeExamples");
        add(examples, "span", "Show example");
        for (const [kind, example] of Object.entries(row.examples)) {
          const i = example.inputs.reduceRight((k, word) => k * n + inputs.indexOf(word), 0);
          const control = button(kind + " · " + row.by_kind[kind], () => {
            select(i);
            panels.querySelectorAll("button")[position].focus({preventScroll: true});
          });
          const position = panels.querySelectorAll("button").length;
          examples.append(control);
        }
      }
    }
  }
  function change(name) {
    op = name;
    for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.textContent === op));
    fields[2].parentElement.hidden = op !== "mad";
    const pairs = Object.values(devices).map(d => d.operations[op].words);
    const mismatch = pairs[0][0].findIndex((_, i) => pairs.some(([x, y]) => x[i] !== y[i]));
    select(mismatch < 0 ? 1 : mismatch);
  }
  for (const name of ops) tabs.append(button(name, () => change(name)));
  change(ops[0]);
}

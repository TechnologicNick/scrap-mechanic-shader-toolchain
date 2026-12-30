"use strict";

const glassProbes = new Map();
let glassProbe = null;
function loadGlassProbe(data) {
  for (const entry of (Array.isArray(data) ? data : data ? [data] : [])) {
    glassProbes.set(entry.selector, entry);
    glassProbe ??= entry;
  }
}

function openGlass() {
  if (!glassProbes.has(current.selector)) return;
  glassProbe = glassProbes.get(current.selector);
  $("evidence").close();
  $("summaryMode").value = "glass";
  $("openSummary").click();
}

// Use identical coordinates and sampler settings on each measured device.
// The grid shows only alpha. The counts also cover all other output lanes.
function renderGlass(root) {
  const {devices, selector, offset, premise} = glassProbe, id = selector.slice(10);
  const add = traceElement, count = n => n.toLocaleString("en-US");
  const control = Boolean(glassProbe.control);
  const isolatedLabel = control ? "Deliberate swap" : "Single swap";
  const orderedLabel = glassProbe.programs.restored === glassProbe.programs.fxc ? "Ordered (FXC)" : "Restored";
  const titles = {fxc: "Raw FXC", isolated: isolatedLabel, restored: orderedLabel};
  $("summaryTitle").textContent = "Glass alpha · " + shaders.get(id).source_name;
  $("summaryStats").textContent = Object.entries(devices).map(([name, row]) =>
    (name === "warp" ? "WARP" : row.adapter) + " · " + count(row.differences.fxc) +
    " / " + count(row.cases.length * 512) + " raw FXC words differ" +
    (control ? " · " + count(row.differences.isolated) + " after deliberate swap" : "")).join("  |  ");
  $("glassDownload").href = id === "EC21452B378AE81B" ? "glass-probe.zip" : "glass-probe-" + id + ".zip";
  root.replaceChildren();
  root.className = "probeBoard";
  const controls = add(root, "div", "", "probeOps");
  const choice = add(controls, "select", "", "glassVariant");
  choice.setAttribute("aria-label", "Glass variant");
  for (const key of glassProbes.keys()) {
    const variant = key.slice(10);
    choice.add(new Option(shaders.get(variant).source_name + " · " + variant, variant));
  }
  choice.value = id;
  choice.disabled = glassProbes.size < 2;
  choice.onchange = () => {
    $("proofSummary").close();
    history.pushState(null, "", "#" + choice.value + "/diff/glass");
    navigate(shaders.get(choice.value), DIFF, 0, true);
  };
  function link(label, path) {
    const a = add(controls, "a", label);
    a.href = "#" + id + "/diff/" + path;
    a.onclick = e => {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      $("proofSummary").close();
      if (location.hash !== a.hash) history.pushState(null, "", a.hash);
      navigate(shaders.get(id), DIFF, 0, true);
    };
  }
  link("Open max · DWORD " + offset, "rebuilt/" + offset);
  if (!control) link("Trace swap · " + premise, "premise/" + premise);
  const intro = control ?
    "Game and FXC both put the frame alpha first in the final max. A separate copy reverses that one instruction." :
    "Game and FXC reverse the inputs to the final max on both targets.";
  add(root, "p", intro + " The probe sets both transparency fields in " +
    "CB_GLASS (b" + (glassProbe.glass_buffer_slot ?? 0) + ") to −1 and fills the frame with one alpha value.");
  const proof = glassProbe.reasoning;
  if (proof) {
    const verdict = key => key + ".smt2 · " + proof.checks[key].solver_result.toUpperCase() + " — ";
    const details = add(root, "details", "", "glassProof");
    add(details, "summary", control ? "Why this one change can affect both alpha channels" :
      "Why the two alpha channels depend on " + premise);
    add(details, "p", (control ?
      "Compare FXC to the deliberately edited copy. Remove the only symmetry equation from control.smt2." :
      "Drop only this max symmetry equation. The other " + count(proof.remaining_equations) +
      " equations stay in place.") + " The capture ZIP includes three solver queries under checks/.");
    add(details, "p", verdict("other-goals") + "The other " + count(proof.other_obligations) +
      " checks still hold, and both inputs to max agree.");
    add(details, "p", verdict("signed-zero") + "Suppose the sample is −0, opacity is +0 and max picks the " +
      "second input on this tie. " + (control ? "Raw FXC returns +0 and the edited copy returns −0" :
      "The game returns +0 and raw FXC returns −0") + " on both targets.");
    add(details, "p", verdict("witness") + "One assignment in the abstract model produces that difference. " +
      "The device results below come from separate draws.");
  }
  const form = add(root, "div", "", "probeInputs glassInputs");
  function choose(label, items) {
    const select = add(add(form, "label", label), "select");
    select.setAttribute("aria-label", label);
    for (const [value, text] of items) select.add(new Option(text, value));
    return select;
  }
  const cases = Object.values(devices)[0].cases;
  const inputs = new Set(cases.map(c => c.frame_alpha));
  const filter = choose("Sampler s11", [["point", "Point · stress"], ["linear", "Linear · usual"]]);
  const alpha = choose("Frame alpha", [...inputs].map(word => [word, describeWord(word)]));
  const against = choose("Compare game to", Object.entries(titles));
  against.value = control ? "isolated" : "fxc";
  const output = choose("Target", [[0, "SV_Target0.w"], [1, "SV_Target1.w"]]);
  const pixel = choose("Pixel (x, y)", Array.from({length: 64}, (_, i) => [i, position(i)]));
  const message = add(root, "p", "", "gridHint");
  const results = add(root, "div", "", "probeResults glassResults");
  const matrices = [];
  function position(i) { return "(" + i % 8 + ", " + Math.floor(i / 8) + ")"; }
  function show() {
    const start = 64 * Number(output.value);
    results.replaceChildren();
    matrices.length = 0;
    for (const [name, device] of Object.entries(devices)) {
      const row = device.cases.find(c => c.filter === filter.value && c.frame_alpha === Number(alpha.value));
      const panel = add(results, "section");
      panel.classList.toggle("hasDifferences", row.captures[against.value].different > 0);
      add(panel, "h4", name === "warp" ? "WARP · " + device.adapter : device.adapter);
      const grid = add(panel, "div", "", "pairGrid glassGrid");
      grid.setAttribute("aria-hidden", "true");
      const data = row.alpha;
      let changes = 0;
      for (let i = 0; i < 64; ++i) {
        const match = data.original[start + i] === data[against.value][start + i];
        if (!match) ++changes;
        const cell = add(grid, "span", "", match ? "matches" : "differs");
        cell.title = position(i) + " · " + describeWord(data.original[start + i]) + " → " +
          describeWord(data[against.value][start + i]);
        cell.onclick = () => select(i);
      }
      add(panel, "p", changes + " / 64 alpha values differ on this target", "pairCount");
      const values = add(panel, "div");
      values.setAttribute("aria-live", "polite");
      matrices.push({data, grid, values});
      const {fxc, isolated, restored} = row.captures;
      add(panel, "p", "Across all 512 words · FXC " + count(fxc.different) +
        " different · " + isolatedLabel + " " + count(isolated.different) +
        " · " + orderedLabel + " " + count(restored.different),
        "glassCount");
    }
    const first = Array.from({length: 64}, (_, i) => i).find(i =>
      matrices.some(({data}) => data.original[start + i] !== data[against.value][start + i]));
    select(first ?? Number(pixel.value));
  }
  function select(i) {
    pixel.value = String(i);
    const index = Number(output.value) * 64 + i;
    message.textContent = "Select a pixel. Orange marks differences from the game in " + titles[against.value] +
      ". Showing " + position(i) + ".";
    for (const {data, grid, values} of matrices) {
      grid.querySelector(".picked")?.classList.remove("picked");
      grid.children[i].classList.add("picked");
      values.replaceChildren();
      for (const [side, title] of [["original", "Game DXBC"], ...Object.entries(titles)]) {
        const row = add(values, "div", "", "probePair");
        add(row, "span", title);
        const word = data[side][index];
        add(row, "code", describeWord(word), word !== data.original[index] ? "wordChanged" : "");
      }
    }
  }
  filter.onchange = alpha.onchange = output.onchange = against.onchange = show;
  pixel.onchange = () => select(Number(pixel.value));
  show();
}

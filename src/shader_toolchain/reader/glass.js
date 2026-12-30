"use strict";

let glassProbe = null;
function loadGlassProbe(data) { glassProbe = data; }

function openGlass() {
  if (!glassProbe || current.selector !== glassProbe.selector) return;
  $("evidence").close();
  $("summaryMode").value = "glass";
  $("openSummary").click();
}

// Use identical coordinates and sampler settings on each measured device.
// The grid shows only alpha. The counts also cover all other output lanes.
function renderGlass(root) {
  const {devices, selector, offset, premise} = glassProbe, id = selector.slice(10);
  const add = traceElement, count = n => n.toLocaleString("en-US");
  root.replaceChildren();
  root.className = "probeBoard";
  const controls = add(root, "div", "", "probeOps");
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
  link("Trace swap · " + premise, "premise/" + premise);
  add(root, "p", "This shader writes max(frame.a, alpha) to both targets. We set both glass transparencies " +
    "to −1 and fill the frame with one alpha value. Try the usual linear filter and the point filter.");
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
      panel.classList.toggle("hasDifferences", device.differences.fxc > 0);
      add(panel, "h4", name === "warp" ? "WARP · " + device.adapter : device.adapter);
      const grid = add(panel, "div", "", "pairGrid glassGrid");
      grid.setAttribute("aria-hidden", "true");
      const data = row.alpha;
      let changes = 0;
      for (let i = 0; i < 64; ++i) {
        const match = data.original[start + i] === data.fxc[start + i];
        if (!match) ++changes;
        const cell = add(grid, "span", "", match ? "matches" : "differs");
        cell.title = position(i) + " · " + describeWord(data.original[start + i]) + " → " +
          describeWord(data.fxc[start + i]);
        cell.onclick = () => select(i);
      }
      add(panel, "p", changes + " / 64 alpha values differ on this target", "pairCount");
      const values = add(panel, "div");
      values.setAttribute("aria-live", "polite");
      matrices.push({data, grid, values});
      const {fxc, isolated, restored} = row.captures;
      add(panel, "p", "Across all 512 words · FXC " + count(fxc.different) +
        " different · Single swap " + count(isolated.different) + " · Restored " + count(restored.different),
        "glassCount");
    }
    const first = Array.from({length: 64}, (_, i) => i).find(i =>
      matrices.some(({data}) => data.original[start + i] !== data.fxc[start + i]));
    select(first ?? Number(pixel.value));
  }
  function select(i) {
    pixel.value = String(i);
    const index = Number(output.value) * 64 + i;
    message.textContent = "Select a pixel. Orange marks differences between the game and raw FXC. " +
      "Showing " + position(i) + ".";
    for (const {data, grid, values} of matrices) {
      grid.querySelector(".picked")?.classList.remove("picked");
      grid.children[i].classList.add("picked");
      values.replaceChildren();
      for (const [side, title] of [["original", "Game DXBC"], ["fxc", "Raw FXC"],
        ["isolated", "Single swap"], ["restored", "Restored"]]) {
        const row = add(values, "div", "", "probePair");
        add(row, "span", title);
        const word = data[side][index];
        add(row, "code", describeWord(word), word !== data.original[index] ? "wordChanged" : "");
      }
    }
  }
  filter.onchange = alpha.onchange = output.onchange = show;
  pixel.onchange = () => select(Number(pixel.value));
  show();
}

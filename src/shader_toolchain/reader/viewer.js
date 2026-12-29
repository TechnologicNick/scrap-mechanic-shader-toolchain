"use strict";

const $ = id => document.getElementById(id);
const stages = {pixel: "PS", vertex: "VS", compute: "CS"};
const examples = new Map([
  ["9DDDCDCF5761B059", "Painted part"],
  ["9CBE21E9D91CB15D", "Painted part"],
  ["6DDCABEAA8689B79", "Packed placement"],
  ["FFD8D5BCBA95D168", "Editor overlay"],
  ["782FADFA28A432D6", "Tinted glass"],
  ["442F82453407E722", "Laser displacement"],
  ["1442067643B60FA6", "Skinning"],
  ["353C0AD07B4CB6C0", "Three morph poses"],
]);
const loaded = new Map();
const shaders = new Map();
let variants = [], results = [], displayed = 0;
let current, moduleData, tab = 0, stage = "", pinned, linked;
let activeLines = [], toastTimer;

function button(text, action, css = "") {
  const b = document.createElement("button");
  b.className = css;
  b.textContent = text;
  b.onclick = action;
  return b;
}

function announce(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 2500);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    announce("Copied to clipboard");
  } catch {
    announce("Clipboard unavailable. Select the text to copy it.");
  }
}

function label(group) {
  if (group === "gbuffer") return "G-buffer";
  if (group === "gforward") return "G-forward";
  if (group === "ssgi") return "SSGI";
  if (group.includes("PS") || group.includes("CS") || group.includes("VS")) return group;
  return group.charAt(0).toUpperCase() + group.slice(1).replaceAll("_", " ");
}

function title(row) {
  return examples.get(row.id) || label(row.group);
}

function detail(row) {
  const flags = row.defines.filter(flag => !flag.endsWith("_SHADER")
    && !flag.startsWith("TRANSFER_") && !flag.startsWith("PS_PERM_"));
  const text = flags.map(flag => flag.replace(/^[PV]S_/, "").replaceAll("_", " ").toLowerCase());
  return text.join(" · ") || row.entry_point;
}

function counts(rows, field) {
  const map = new Map();
  for (const row of rows) map.set(row[field], (map.get(row[field]) || 0) + 1);
  return map;
}

function choices(select, values, placeholder, format) {
  const old = select.value;
  select.replaceChildren(new Option(placeholder, ""));
  for (const [value, count] of [...values].sort(([a], [b]) => a.localeCompare(b))) {
    select.add(new Option(format(value) + "  (" + count + ")", value));
  }
  select.value = values.has(old) ? old : "";
}

function related(row, base) {
  return row.source_name === base.source_name
    && loaded.get(base.source_name)?.links[base.signature]?.includes(row.signature);
}

function flagDistance(a, b) {
  return a.filter(x => !b.includes(x)).length + b.filter(x => !a.includes(x)).length;
}

function searchResults() {
  const moduleName = $("module").value;
  const terms = $("query").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const scope = variants.filter(row => (!moduleName || row.source_name === moduleName)
    && (!linked || related(row, linked)));
  const available = counts(scope, "stage");
  $("stages").replaceChildren();
  if (!available.has(stage)) stage = "";
  for (const [key, name] of [["", "All"], ["vertex", "Vertex"], ["pixel", "Pixel"], ["compute", "Compute"]]) {
    const b = button(name, () => {
      stage = key;
      $("group").value = "";
      if (pinned && stage && pinned.stage !== stage) {
        unpin();
        draw();
      }
      searchResults();
    });
    b.disabled = Boolean(key) && !available.has(key);
    b.setAttribute("aria-pressed", String(key === stage));
    $("stages").append(b);
  }
  const inStage = scope.filter(row => !stage || stage === row.stage);
  choices($("group"), counts(inStage, "group"), "All passes and features", label);
  const group = $("group").value;
  results = inStage.filter(row => (!group || row.group === group) && terms.every(term => {
    const negative = term.startsWith("-");
    const word = negative ? term.slice(1) : term;
    if (!word) return true;
    const match = word.startsWith("=") ? row.flags.includes(word.slice(1)) : row.search.includes(word);
    return negative ? !match : match;
  }));
  if (linked || pinned) {
    const base = linked || pinned;
    const distance = row => linked ? flagDistance(row.transfers, base.transfers)
      : flagDistance(row.flags, base.flags);
    const ranks = new Map(results.map(row => [row, distance(row)]));
    results.sort((a, b) => ranks.get(a) - ranks.get(b));
  }
  $("linked").hidden = !linked;
  if (linked) {
    $("linked").replaceChildren(button("×  Compatible with " + stages[linked.stage] + " "
      + linked.id.slice(0, 8), () => { linked = null; stage = ""; searchResults(); }));
  }
  $("matches").textContent = results.length.toLocaleString("en-US") + (results.length === 1 ? " variant" : " variants");
  displayed = 0;
  $("results").replaceChildren();
  $("results").scrollTop = 0;
  if (results.length) showMore();
  else {
    const note = document.createElement("p");
    note.className = "empty";
    note.textContent = "No variants match. Use Reset to clear filters or choose All modules.";
    $("results").append(note);
  }
  for (const chip of $("defines").children) {
    chip.setAttribute("aria-pressed", String(terms.includes("=" + chip.textContent.toLowerCase())));
  }
}

function showMore() {
  const list = $("results");
  list.querySelector(".more")?.remove();
  const end = Math.min(results.length, displayed + 80);
  const fragment = document.createDocumentFragment();
  for (; displayed < end; ++displayed) {
    const row = results[displayed];
    const b = button("", () => navigate(row), "variant");
    b.dataset.id = row.id;
    b.setAttribute("aria-current", String(current === row));
    const mark = document.createElement("em");
    mark.className = row.stage;
    mark.textContent = stages[row.stage];
    const name = document.createElement("strong");
    name.textContent = $("module").value ? title(row) : row.source_name;
    const id = document.createElement("code");
    id.textContent = row.id.slice(0, 8);
    const sub = document.createElement("small");
    sub.textContent = $("module").value ? detail(row) : title(row) + " · " + detail(row);
    b.title = row.selector + "\n" + row.defines.join(" ");
    b.append(mark, name, id, sub);
    fragment.append(b);
  }
  if (end < results.length) fragment.append(button("Show more", showMore, "more"));
  list.append(fragment);
}

function filterByFlag(flag) {
  const query = $("query");
  const terms = query.value.split(/\s+/).filter(Boolean);
  const term = "=" + flag;
  const selected = terms.findIndex(t => t.toUpperCase() === term);
  if (selected === -1) terms.push(term);
  else terms.splice(selected, 1);
  query.value = terms.join(" ");
  searchResults();
  document.body.classList.add("browsing");
}

function clearFilters() {
  $("group").value = "";
  $("query").value = "";
  stage = "";
  linked = null;
}

function showMatches() {
  if (!current) return;
  unpin();
  clearFilters();
  linked = current;
  $("module").value = current.source_name;
  searchResults();
  document.body.classList.add("browsing");
  announce("Matched by original registers and semantics. Draw pairings are unknown.");
}

function unpin() {
  pinned = null;
  $("comparison").hidden = true;
  $("compare").setAttribute("aria-pressed", "false");
  $("compare").textContent = "Compare";
}

function compare() {
  if (pinned) unpin();
  else {
    clearFilters();
    pinned = current;
    stage = current.stage;
    $("module").value = current.source_name;
    $("compare").setAttribute("aria-pressed", "true");
    $("compare").textContent = "End comparison";
    document.body.classList.add("browsing");
  }
  searchResults();
  draw();
}

function loadShaderModule(data) {
  loaded.set(data.name, data);
  if (current.source_name === data.name) {
    moduleData = data;
    draw();
  }
}

function loadSource(row) {
  const data = loaded.get(row.source_name);
  if (data) {
    moduleData = data;
    draw();
    return;
  }
  moduleData = null;
  $("code").textContent = "Loading " + row.source_name + "…";
  $("tabs").replaceChildren();
  $("tools").hidden = true;
  $("peers").hidden = true;
  const script = document.createElement("script");
  script.src = "_reader/module-" + row.source_name + ".js";
  script.onerror = () => {
    if (current.source_name === row.source_name) {
      $("code").textContent = "Unable to load " + script.src + ". Keep index.html beside its _reader folder.";
    }
  };
  document.head.append(script);
}

function fileList(row) {
  return [row.source, row.bindings, ...row.libraries];
}

function tabNames(row) {
  return ["HLSL", "Bindings", ...row.libraries.map(name => name.split(".lib.").pop()), "DXBC", "Reflection"];
}

function readLines(row, file) {
  return moduleData.code[row.selector][file].map(index => moduleData.lines[index]);
}

function selectLine(line) {
  $("code").querySelector(".active")?.classList.remove("active");
  const target = $("code").querySelector('.line[data-line="' + line + '"]');
  if (target) {
    target.classList.add("active");
    target.scrollIntoView({block: "center", inline: "nearest"});
    $("location").textContent = "Line " + line + " of " + activeLines.length;
  } else {
    $("editor").scrollTo(0, 0);
    $("location").textContent = activeLines.length.toLocaleString("en-US") + " lines";
  }
}

function draw() {
  if (!moduleData) return;
  const tabs = tabNames(current);
  const file = fileList(current)[tab];
  const listing = !file;
  activeLines = readLines(current, tab);
  const own = listing ? new Map() : symbolsIn(activeLines, tab);
  const entry = (tab ? symbolsIn(readLines(current, 0), 0) : own).get(current.entry_point);
  $("entry").disabled = !entry;
  $("entry").onclick = () => navigate(current, 0, entry.line);
  const targets = new Map(own);
  if (!tab) {
    for (const [name, value] of symbolsIn(readLines(current, 1), 1)) {
      if (!targets.has(name)) targets.set(name, value);
    }
  }
  const baseTab = pinned && tabNames(pinned).indexOf(tabs[tab]);
  const before = pinned && pinned !== current && baseTab >= 0 ? readLines(pinned, baseTab) : null;
  const {html, added, removed} = renderLines(activeLines, before, targets, listing);
  $("code").innerHTML = html;
  for (const token of $("code").querySelectorAll(".line:not(.remove) .string")) {
    const name = token.textContent.slice(1, -1);
    const index = fileList(current).findIndex(path => path.endsWith("/" + name));
    if (index >= 0) {
      token.closest(".line").classList.add("include");
      token.title = "View " + tabs[index];
      token.onclick = () => navigate(current, index);
    }
  }
  $("tabs").replaceChildren(...tabs.map((name, index) => {
    const b = button(name, () => navigate(current, index));
    b.setAttribute("aria-pressed", String(tab === index));
    return b;
  }));
  $("tools").hidden = false;
  $("file").hidden = listing;
  if (file) {
    $("file").href = file;
    $("file").title = "Open " + file;
  }
  $("symbols").hidden = !own.size;
  $("symbols").replaceChildren(new Option("Jump to symbol…", ""));
  for (const [name, location] of own) $("symbols").add(new Option(name, location.line));
  $("comparison").hidden = !pinned;
  if (pinned) {
    const base = button(title(pinned) + " " + pinned.id.slice(0, 8), () => navigate(pinned));
    $("comparison").replaceChildren("Base", base);
    if (current === pinned) $("comparison").append("Select another variant to compare.");
    else if (!before) $("comparison").append("No corresponding file in base.");
    else {
      const plus = document.createElement("span"), minus = document.createElement("span");
      plus.className = "plus";
      minus.className = "minus";
      plus.textContent = "+" + added;
      minus.textContent = "−" + removed;
      $("comparison").append(plus, minus, added || removed ? "lines" : "Identical files");
      if (added || removed) {
        const starts = [...$("code").querySelectorAll(".add,.remove")].filter(
          el => !el.previousElementSibling?.matches(".add,.remove"));
        let change = -1;
        const next = button("Next change ↓", () => {
          change = (change + 1) % starts.length;
          starts[change].scrollIntoView({block: "center"});
          next.textContent = "Next change ↓ " + (change + 1) + "/" + starts.length;
        });
        $("comparison").append(next);
      }
    }
  }
  const matches = variants.filter(row => related(row, current));
  $("peers").hidden = !matches.length;
  $("peers").textContent = (current.stage === "pixel" ? "VS" : "PS") + " matches · " + matches.length;
  let status = "Exported source";
  if (listing) status = "Original DXBC · " + (tab === tabs.length - 1 ? "Compiler declarations" : "Instruction listing");
  else if (current.state === "edited") status = "Edited source · original validation does not apply";
  else if (current.semantic_traced_outputs != null) {
    const n = current.semantic_traced_outputs;
    status = n + (n === 1 ? " traced output" : " traced outputs");
    if (current.semantic_traced_loops) status += " · Loops traced for two iterations";
    status += " · Saved source";
  }
  $("status").textContent = status;
  selectLine(hashState().line);
}

function hashState() {
  const match = location.hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})(?:\/(\d+))?(?:\/L(\d+))?$/i);
  return match ? {row: shaders.get(match[1].toUpperCase()), tab: Number(match[2]) || 0,
    line: Number(match[3]) || 0} : {};
}

function navigate(row, file = 0, line = 0, restore = false) {
  if (!row) return;
  if (file < 0 || file >= tabNames(row).length) file = 0;
  const hash = "#" + row.id + (file || line ? "/" + file : "") + (line ? "/L" + line : "");
  if (!restore && hash !== location.hash) history.pushState(null, "", hash);
  document.body.classList.remove("browsing");
  if (!restore && current === row && tab === file && moduleData) {
    selectLine(line);
    return;
  }
  if (pinned && (row.stage !== pinned.stage || row.source_name !== pinned.source_name)) {
    unpin();
  }
  if (restore || ($("module").value && $("module").value !== row.source_name)) {
    clearFilters();
    $("module").value = row.source_name;
    searchResults();
  }
  current = row;
  tab = file;
  $("results").querySelector('[aria-current=true]')?.setAttribute("aria-current", "false");
  $("results").querySelector('[data-id="' + row.id + '"]')?.setAttribute("aria-current", "true");
  document.title = row.source_name + " · " + title(row) + " · " + stages[row.stage];
  $("name").textContent = row.source_name;
  $("entry").textContent = row.entry_point;
  $("entry").disabled = true;
  $("profile").textContent = stages[row.stage].toLowerCase() + "_5_0";
  $("selector").textContent = row.selector;
  $("description").textContent = examples.has(row.id) ? title(row) + " · " + label(row.group) : title(row);
  $("toggle").textContent = "Flags · " + row.defines.length;
  const terms = $("query").value.split(/\s+/);
  $("defines").replaceChildren(...row.defines.map(flag => {
    const b = button(flag, () => filterByFlag(flag));
    b.title = "Filter for exactly " + flag;
    b.setAttribute("aria-pressed", String(terms.includes("=" + flag)));
    return b;
  }));
  loadSource(row);
}

function loadShaderCatalog(catalog) {
  variants = catalog;
  const ranks = new Map([...examples.keys()].map((id, i) => [id, i]));
  for (const row of variants) {
    row.id = row.selector.slice(10);
    row.flags = row.defines.map(s => s.toLowerCase());
    row.transfers = row.flags.filter(s => s.startsWith("transfer_"));
    row.search = [row.source_name, row.selector, row.entry_point, row.group, title(row), detail(row),
      row.stage, stages[row.stage], "0x" + row.id, "#" + row.bundle_index, ...row.defines].join(" ").toLowerCase();
    shaders.set(row.id, row);
  }
  variants.sort((a, b) => (ranks.get(a.id) ?? 100) - (ranks.get(b.id) ?? 100)
    || a.source_name.localeCompare(b.source_name) || a.group.localeCompare(b.group)
    || a.defines.length - b.defines.length || a.id.localeCompare(b.id));
  const modules = counts(variants, "source_name");
  $("totals").textContent = modules.size + (modules.size === 1 ? " module · " : " modules · ")
    + variants.length.toLocaleString("en-US") + (variants.length === 1 ? " variant" : " variants");
  choices($("module"), modules, "All modules", name => name);
  if (window.matchMedia("(max-width: 660px)").matches) $("wrap").click();
  const state = hashState();
  navigate(state.row || variants[0], state.tab || 0, state.line || 0, true);
}

$("module").onchange = () => {
  unpin();
  clearFilters();
  searchResults();
  if ($("module").value) navigate(results[0]);
  else draw();
};
$("group").onchange = searchResults;
$("query").oninput = () => {
  const id = $("query").value.trim().toUpperCase().replace(/^(?:SM_SHADER_|0X)/, "");
  if (shaders.has(id)) {
    unpin();
    clearFilters();
    $("module").value = shaders.get(id).source_name;
    $("query").value = id;
    searchResults();
    navigate(shaders.get(id));
  } else searchResults();
};
$("query").onkeydown = event => {
  if (event.key === "Enter" && results.length) navigate(results[0]);
};
$("reset").onclick = () => {
  unpin();
  clearFilters();
  searchResults();
  draw();
};
$("results").onscroll = () => {
  const panel = $("results");
  if (displayed < results.length && panel.scrollTop + panel.clientHeight > panel.scrollHeight - 200) showMore();
};
$("peers").onclick = showMatches;
$("compare").onclick = compare;
$("toggle").onclick = () => {
  $("defines").hidden = !$("defines").hidden;
  $("toggle").setAttribute("aria-expanded", String(!$("defines").hidden));
};
$("wrap").onclick = () => {
  $("wrap").setAttribute("aria-pressed", String($("editor").classList.toggle("wrap")));
};
$("symbols").onchange = () => {
  if ($("symbols").value) navigate(current, tab, Number($("symbols").value));
  $("symbols").value = "";
};
$("code").onclick = event => {
  const token = event.target.closest(".jump");
  if (token) navigate(current, Number(token.dataset.file), Number(token.dataset.line));
  else if (event.target.matches("a")) {
    const line = Number(event.target.parentElement.dataset.line);
    if (line) navigate(current, tab, line);
  }
};
$("selector").onclick = () => copyText(current.selector);
$("copy").onclick = () => copyText(activeLines.join("\n") + "\n");
$("open").onclick = () => document.body.classList.add("browsing");
$("close").onclick = () => document.body.classList.remove("browsing");
$("editor").onpointerdown = () => document.body.classList.remove("browsing");
document.onkeydown = event => {
  if (event.key === "Escape") document.body.classList.remove("browsing");
  if (event.key === "/" && !event.ctrlKey && !event.metaKey && event.target !== $("query")) {
    event.preventDefault();
    document.body.classList.add("browsing");
    $("query").focus();
    $("query").select();
  }
};
window.onpopstate = () => {
  const state = hashState();
  navigate(state.row || variants[0], state.tab || 0, state.line || 0, true);
};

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
  ["6499CBF6AC5FDE82", "Screen-space GI"],
  ["42264E462628CD0E", "Four shadow channels"],
  ["AEDE88DF42CB8FB5", "Reprojected shadows"],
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
  const inGroup = inStage.filter(row => !group || row.group === group);
  choices($("validation"), counts(inGroup.map(row => ({result: activeValidation(row)})), "result"),
    packedView ? (restoredView ? "Packed ordered" : "Packed FXC") + " · all results" :
      restoredView ? "Restored order · all results" : "All validation results", key => verdicts[key]);
  const validation = $("validation").value;
  results = inGroup.filter(row => (!validation || activeValidation(row) === validation) && terms.every(term => {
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
    const b = button("", () => {
      if (current?.source_name === row.source_name && tab >= sharedTab(current)) {
        // Keep the passage in view when changing flags on the same shared file.
        const editor = $("editor");
        const position = [editor.scrollLeft, editor.scrollTop];
        navigate(row, sharedTab(row) + tab - sharedTab(current), hashState().line);
        editor.scrollTo(...position);
      } else selectVariant(row);
    }, "variant");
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
    const verdict = document.createElement("span");
    verdict.className = "validation";
    verdict.dataset.result = activeValidation(row);
    verdict.textContent = verdicts[activeValidation(row)] + (packedView ? " · Packed" :
      restoredView && row.restored ? " · Restored" : "");
    b.title = row.selector + "\n" + row.defines.join(" ") + "\n" + verdict.textContent;
    b.append(mark, name, id, sub, verdict);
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
  $("validation").value = "";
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
    if (tab === DIFF || tab >= sharedTab(current)) navigate(current);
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
  $("verdict").hidden = true;
  $("delta").hidden = true;
  $("editor").hidden = false;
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
  $("sharedPath").hidden = true;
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
  const names = ["HLSL", "Bindings", ...row.libraries.map(name => name.split(".lib.").pop()), "DXBC", "Reflection"];
  if (moduleData.shared.length) names.push("Shared");
  return names;
}

function sharedTab(row) {
  // Keep the original file numbers stable for existing bookmarks.
  return 4 + row.libraries.length;
}

function readLines(row, file) {
  return moduleData.code[row.selector][file].map(index => moduleData.lines[index]);
}

function selectLine(line) {
  $("code").querySelector(".active")?.classList.remove("active");
  const target = $("code").querySelector('.line[data-line="' + line + '"]');
  const jump = $("lineDXBC");
  const offset = sharedTab(current);
  const source = target && current.hasSourceMap && (tab >= offset
    ? otherSource(true, tab - offset, line)
    : tab < fileList(current).length && {file: tab, line});
  jump.hidden = !source;
  if (source) {
    jump.textContent = "DXBC · L" + line + " ↗";
    jump.href = "#" + current.id + diffBase() + "/source/" + source.file + "/" + source.line;
    jump.title = tab >= offset
      ? "Find instructions for the identical line in " + fileList(current)[source.file] + " · L" + source.line
      : "Find the rebuilt instructions attributed to this source line";
  }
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
  const offset = sharedTab(current);
  const files = moduleData.shared;
  const shared = files[tab - offset];
  if (tab >= offset && !shared) tab = 0;
  const diff = tab === DIFF;
  const buttons = tabs.map((name, index) => {
    const b = button(name, () => navigate(current, index));
    b.setAttribute("aria-pressed", String((shared ? offset : tab) === index));
    return b;
  });
  const compareDXBC = button("DXBC diff", () => navigate(current, DIFF));
  compareDXBC.title = "Original shader versus a fresh FXC compile of this HLSL";
  compareDXBC.setAttribute("aria-pressed", String(diff));
  buttons.splice(offset - 1, 0, compareDXBC);
  $("tabs").replaceChildren(...buttons);
  const selectedTab = $("tabs").querySelector('[aria-pressed=true]');
  if (selectedTab) selectedTab.scrollIntoView({block: "nearest", inline: "nearest"});
  const matches = variants.filter(row => related(row, current));
  $("peers").hidden = !matches.length;
  $("peers").textContent = (current.stage === "pixel" ? "VS" : "PS") + " matches · " + matches.length;
  $("delta").hidden = !diff;
  $("editor").hidden = $("tools").hidden = diff;
  $("sharedPath").hidden = !shared;
  $("verdict").hidden = true;
  if (diff) {
    const entry = symbolsIn(readLines(current, 0), 0).get(current.entry_point);
    $("entry").disabled = !entry;
    $("entry").onclick = () => navigate(current, 0, entry.line);
    $("code").replaceChildren();
    activeLines = [];
    requestDiff(current);
    return;
  }
  const file = fileList(current)[tab];
  const listing = !file && !shared;
  activeLines = shared ? shared.lines.map(i => moduleData.lines[i]) : readLines(current, tab);
  const own = listing ? new Map() : symbolsIn(activeLines, tab);
  const targets = shared ? sharedSymbols(files, moduleData.lines, offset, current.column) : new Map(own);
  if (shared) {
    // Prefer the active definition of an overloaded entry in the symbol menu.
    for (const [name, target] of targets) if (target.file === tab) own.set(name, target);
  }
  const entry = (shared ? targets : tab ? symbolsIn(readLines(current, 0), 0) : own).get(current.entry_point);
  $("entry").disabled = !entry;
  $("entry").onclick = () => navigate(current, entry.file, entry.line);
  if (!tab) {
    for (const [name, value] of symbolsIn(readLines(current, 1), 1)) {
      if (!targets.has(name)) targets.set(name, value);
    }
  }
  const baseTab = pinned && tabNames(pinned).indexOf(tabs[tab]);
  const before = pinned && pinned !== current && baseTab >= 0 ? readLines(pinned, baseTab) : null;
  const {html, added, removed} = renderLines(activeLines, before, targets, listing);
  $("code").innerHTML = html;
  if (shared) {
    const inactive = inactiveLines(shared, current.column);
    for (const line of $("code").children) {
      if (inactive.has(Number(line.dataset.line))) line.classList.add("inactive");
    }
    $("code").classList.toggle("dim", $("dim").checked);
    $("sharedRoot").textContent = files[0].path;
    $("sharedFile").hidden = files.length === 1;
    $("sharedFile").replaceChildren(...files.map((f, index) => new Option(
      index ? f.path : "Module source", String(offset + index)
    )));
    $("sharedFile").value = String(tab);
    $("dimLabel").hidden = !shared.guards.length;
  }
  for (const token of $("code").querySelectorAll(".line:not(.remove) .string")) {
    const name = token.textContent.slice(1, -1);
    const index = shared
      ? (Object.hasOwn(shared.includes, name) ? offset + shared.includes[name] : -1)
      : fileList(current).findIndex(path => path.endsWith("/" + name));
    if (index >= 0) {
      token.closest(".line").classList.add("include");
      token.title = "View " + (shared ? files[index - offset].path : tabs[index]);
      token.onclick = () => navigate(current, index);
    }
  }
  $("file").hidden = !file;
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
  let status = "Exported source";
  if (shared) status = "Shared HLSL · " + shared.path;
  else if (listing) status = "Original DXBC · " + (tab === offset - 1 ? "Compiler declarations" : "Instruction listing");
  else if (current.state === "edited") status = "Edited source · original validation does not apply";
  else if (current.semantic_traced_outputs != null) {
    const n = current.semantic_traced_outputs;
    status = n + (n === 1 ? " traced output" : " traced outputs");
    const loops = current.semantic_traced_loops;
    if (loops) status += " · " + loops + (loops === 1 ? " loop" : " loops");
    status += " · Saved source";
  }
  $("status").textContent = status;
  selectLine(hashState().line);
}

function hashState() {
  const hash = location.hash.replace(/\/diff(?:\/restored)?(?:\/packed)?(?=\/|$)/i, "/diff");
  const model = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/model(?:\/(\d+))?$/i);
  if (model) return {
    row: shaders.get(model[1].toUpperCase()), tab: DIFF, mode: "asm", model: Number(model[2]) || 0,
  };
  const glass = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/glass$/i);
  if (glass) return {row: shaders.get(glass[1].toUpperCase()), tab: DIFF, mode: "asm", glass: true};
  const premise = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/premise\/(v\d+)$/i);
  if (premise) return {
    row: shaders.get(premise[1].toUpperCase()), tab: DIFF, mode: "asm", premise: premise[2].toLowerCase(),
  };
  const source = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/source\/(\d+)\/(\d+)$/i);
  if (source) return {
    row: shaders.get(source[1].toUpperCase()), tab: DIFF, mode: "asm",
    source: {file: Number(source[2]), line: Number(source[3])},
  };
  const cases = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/layout\/cases$/i);
  if (cases) return {row: shaders.get(cases[1].toUpperCase()), tab: DIFF, mode: "layout", cases: true};
  const view = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/(names|layout|ssa|hex|words|container|packing|reflection)(?:\/(e\d+))?$/i);
  if (view) return {
    row: shaders.get(view[1].toUpperCase()), tab: DIFF,
    mode: view[2].toLowerCase(), expression: view[3]?.toLowerCase(),
  };
  const word = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})\/diff\/(layout\/)?(original|rebuilt)\/(\d+)$/i);
  if (word) {
    return {
      row: shaders.get(word[1].toUpperCase()), tab: DIFF,
      mode: word[2] ? "layout" : undefined,
      word: {side: word[3].toLowerCase(), offset: Number(word[4])},
    };
  }
  const match = hash.match(/^#(?:SM_SHADER_)?([0-9a-f]{16})(?:\/(shared|diff))?(?:\/(\d+))?(?:\/L(\d+))?$/i);
  if (!match) return {};
  const row = shaders.get(match[1].toUpperCase());
  if (match[2]?.toLowerCase() === "diff") return {row, tab: DIFF, mode: "asm"};
  const offset = match[2] && row ? sharedTab(row) : 0;
  return {row, tab: offset + (Number(match[3]) || 0), line: Number(match[4]) || 0};
}

function selectVariant(row) {
  navigate(row, tab === DIFF ? DIFF : 0);
}

function navigate(row, file = 0, line = 0, restore = false) {
  if (!row) return;
  if (restore && file === DIFF) {
    restoredView = hasOutput(row, true, false) && /\/diff\/restored(?=\/|$)/i.test(location.hash);
    packedView = hasOutput(row, restoredView, true) && /\/diff(?:\/restored)?\/packed(?=\/|$)/i.test(location.hash);
  }
  if ($("evidence").open) $("evidence").close();
  const offset = sharedTab(row);
  const path = file === DIFF ? diffPath() : file >= offset ? "/shared" + (file > offset ? "/" + (file - offset) : "")
    : (file || line ? "/" + file : "");
  const hash = "#" + row.id + path + (line ? "/L" + line : "");
  if (!restore && hash !== location.hash) history.pushState(null, "", hash);
  document.body.classList.remove("browsing");
  if (!restore && current === row && tab === file && moduleData) {
    if (file !== DIFF) selectLine(line);
    else if (diffData?.record.selector === row.selector) showDiff();
    return;
  }
  if (pinned && (row.stage !== pinned.stage || row.source_name !== pinned.source_name || file >= offset || file === DIFF)) {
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
  orderAvailable = catalog.some(row => row.restored || row.packed?.restored !== undefined);
  $("summaryMode").querySelector('[value="layout"]').hidden = !catalog.some(row => row.layout);
  $("orderOffline").hidden = !orderAvailable;
  for (const [ordered, packed] of [[true, false], [false, true], [true, true]]) {
    const option = '[value="' + outputMode(ordered, packed) + '"]';
    const hidden = !catalog.every(row => hasOutput(row, ordered, packed));
    $("backend").querySelector(option).hidden = $("summaryMode").querySelector(option).hidden = hidden;
  }
  $("backend").hidden = [...$("backend").options].filter(o => !o.hidden).length === 1;
  const ranks = new Map([...examples.keys()].map((id, i) => [id, i]));
  for (const row of variants) {
    row.id = row.selector.slice(10);
    row.flags = row.defines.map(s => s.toLowerCase());
    row.transfers = row.flags.filter(s => s.startsWith("transfer_"));
    row.search = [row.source_name, row.selector, row.entry_point, row.group, title(row), detail(row),
      row.stage, stages[row.stage], "0x" + row.id, "#" + row.bundle_index, row.validation,
      changeFilter(changeCategory(row)),
      ...row.assumptions, ...row.defines].join(" ").toLowerCase();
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
  restoreLocation();
}

function restoreLocation() {
  $("proofSummary").close();
  const state = hashState();
  navigate(state.row || variants[0], state.tab || 0, state.line || 0, true);
  const summary = summaryState(location.hash);
  if (summary) showSummary(summary);
}

initDiff();
const showSummary = initSummary();
$("module").onchange = () => {
  unpin();
  clearFilters();
  searchResults();
  if ($("module").value) selectVariant(results[0]);
  else draw();
};
$("group").onchange = searchResults;
$("validation").onchange = searchResults;
$("query").oninput = () => {
  const id = $("query").value.trim().toUpperCase().replace(/^(?:SM_SHADER_|0X)/, "");
  if (shaders.has(id)) {
    unpin();
    clearFilters();
    $("module").value = shaders.get(id).source_name;
    $("query").value = id;
    searchResults();
    selectVariant(shaders.get(id));
  } else searchResults();
};
$("query").onkeydown = event => {
  if (event.key === "Enter" && results.length) selectVariant(results[0]);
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
$("sharedRoot").onclick = () => navigate(current, sharedTab(current));
$("sharedFile").onchange = () => navigate(current, Number($("sharedFile").value));
$("dim").onchange = () => $("code").classList.toggle("dim", $("dim").checked);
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
  if ($("evidence").open || $("proofSummary").open) return;
  if (tab === DIFF && !$("diffBar").hidden) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
      event.preventDefault();
      setSearch(true);
      return;
    }
    if (event.key === "Escape" && !$("diffSearch").hidden) {
      event.preventDefault();
      $("findClose").click();
      return;
    }
    if (event.key === "Escape" && !$("sourcePeek").hidden) {
      event.preventDefault();
      $("sourceClose").click();
      return;
    }
    if (event.target === $("needle")) return;
  }
  if (tab === DIFF && event.key === "F7") {
    event.preventDefault();
    gotoChange(event.shiftKey ? -1 : 1);
  }
  if (event.key === "Escape") document.body.classList.remove("browsing");
  if (event.key === "/" && !event.ctrlKey && !event.metaKey && event.target !== $("query")) {
    event.preventDefault();
    document.body.classList.add("browsing");
    $("query").focus();
    $("query").select();
  }
};
window.onpopstate = restoreLocation;

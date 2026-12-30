"use strict";

// FXC associates locations with the recompiled program only. Neither an
// aligned original instruction nor an SSA match implies source provenance.
function indexLocations(points, files, offsets) {
  const valid = new Set(offsets);
  const locations = new Map(), groups = new Map();
  for (const [offset, file, line, note = ""] of points) {
    if (!valid.has(offset) || locations.has(offset) || !Number.isInteger(offset) ||
        !Number.isInteger(file) || !Number.isInteger(line) || line < 1 ||
        typeof note !== "string" || !files[file]?.[line - 1]) continue;
    const key = file + ":L" + line;
    if (!groups.has(key)) groups.set(key, []);
    const group = groups.get(key);
    const text = files[file][line - 1];
    locations.set(offset, {offset, file, line, note, text, group, index: group.length});
    group.push(offset);
  }
  return locations;
}

function sourceMatches(ref, phrase) {
  if (!ref) return false;
  const line = phrase.match(/^(?:(\d+):)?l(\d+)$/i);
  if (line) return (line[1] === undefined || ref.file === Number(line[1])) &&
    ref.line === Number(line[2]);
  return ref.text.toLowerCase().includes(phrase) || ref.note.toLowerCase().includes(phrase);
}

// Specialization can remove parameters, rename helpers and fold conditions.
// Only offer a text link if the complete line is identical and unique among
// both the selected standalone files and the active shared files. This is
// separate from FXC's attribution, which refers to the standalone files.
function sharedLineLinks(data, variant) {
  const forward = new Map(), reverse = new Map();
  function collect(map, lines, file, inactive) {
    lines.forEach((id, i) => {
      if (inactive?.has(i + 1)) return;
      const text = data.lines[id].trim();
      if (!/\w/.test(text) || text.startsWith("#") || text.startsWith("//")) return;
      map.set(id, map.has(id) ? null : {file, line: i + 1});
    });
  }
  data.code[variant.selector].slice(0, -2).forEach((lines, i) => collect(reverse, lines, i));
  data.shared.forEach((file, i) => collect(forward, file.lines, i, inactiveLines(file, variant.column)));
  return (shared, file, line) => {
    const lines = shared ? data.shared[file]?.lines : data.code[variant.selector][file];
    const id = lines?.[line - 1];
    const from = (shared ? forward : reverse).get(id);
    if (from?.file !== file || from.line !== line) return;
    return (shared ? reverse : forward).get(id) || undefined;
  };
}

let linkedVariant, linkedLines;
function otherSource(shared, file, line) {
  if (current !== linkedVariant) {
    linkedVariant = current;
    linkedLines = sharedLineLinks(moduleData, current);
  }
  return linkedLines(shared, file, line);
}

let fxLocations, fxFiles, activeLocation, followSource = false;

function prepareSource() {
  fxFiles = fileList(current).map((_, i) => readLines(current, i));
  fxLocations = indexLocations(diffData.sourceMap?.points || [], fxFiles, diffData.rebuilt.offsets);
  activeLocation = null;
}

function sourceButton(ref) {
  const title = "Rebuilt HLSL · L" + ref.line + " · " + ref.text.trim()
    + (ref.note ? "\n" + ref.note : "");
  return '<button class="sourceAt" tabindex="-1" title="' + escapeCode(title).replaceAll('"', "&quot;")
    + '" aria-label="Show recompiled HLSL line ' + ref.line + '">L' + ref.line + "</button>";
}

function attachSource(mode) {
  const available = !!fxLocations.size && !["reflection", "container", "packing"].includes(mode);
  $("followSource").hidden = !available;
  $("searchSource").disabled = !available;
  if (!available && $("searchSide").value === "source") $("searchSide").value = "both";
  if (available) {
    for (const [, rebuilt] of diffLines) {
      if (rebuilt) rebuilt.source = fxLocations.get(rebuilt.offset);
    }
  }
  $("sourcePeek").hidden = !available || !followSource;
  $("delta").classList.toggle("following", !$("sourcePeek").hidden);
  $("followSource").ariaPressed = String(!$("sourcePeek").hidden);
}

function displayLocation(ref) {
  activeLocation = ref;
  const preview = $("sourcePreview");
  const assignment = $("sourceAssignment");
  const open = $("sourceOpen");
  const shared = $("sourceShared");
  open.hidden = !ref;
  shared.hidden = true;
  $("sourcePrevious").hidden = $("sourceNext").hidden = !ref || ref.group.length < 2;
  $("sourceCounter").textContent = "";
  preview.replaceChildren();
  assignment.hidden = !ref?.note;
  if (!ref) {
    preview.textContent = "Select an L number in the rebuilt listing to see the HLSL that FXC attributed to it.";
    return;
  }
  const {offset, file, line, note, group, index} = ref;
  open.textContent = tabNames(current)[file] + " · L" + line + " ↗";
  open.href = "#" + current.id + "/" + file + "/L" + line;
  open.title = fileList(current)[file] + " · line " + line;
  const match = otherSource(false, file, line);
  if (match) {
    shared.hidden = false;
    shared.title = "Identical line in " + moduleData.shared[match.file].path + " · L" + match.line;
    shared.href = "#" + current.id + "/shared/" + match.file + "/L" + match.line;
  }
  $("sourceCounter").textContent = "@" + offset + (group.length > 1 ? "  ·  " + (index + 1) + "/" + group.length : "");
  const lines = fxFiles[file];
  const state = {};
  for (let i = Math.max(1, line - 2); i <= Math.min(lines.length, line + 2); i++) {
    const row = document.createElement("div");
    if (i === line) row.className = "selectedSource";
    row.innerHTML = "<span>" + i + "</span><code>" + highlight(lines[i - 1], new Map(), false, state) + "</code>";
    preview.append(row);
  }
  assignment.textContent = note.replaceAll(" <- ", " ← ");
  const selected = preview.querySelector(".selectedSource");
  preview.scrollTop += selected.getBoundingClientRect().top - preview.getBoundingClientRect().top
    - (preview.clientHeight - selected.offsetHeight) / 2;
}

function setSource(open, index = -1) {
  followSource = open;
  $("sourcePeek").hidden = !open;
  $("delta").classList.toggle("following", open);
  $("followSource").ariaPressed = String(open);
  if (!open) return;
  if (index < 0) {
    const code = $("diffCode");
    const focus = code.querySelector(".focus");
    if (focus && diffLines[Number(focus.dataset.index)][1]?.source) index = Number(focus.dataset.index);
    else {
      const top = code.getBoundingClientRect().top;
      const next = [...code.querySelectorAll(".sourceAt")].find(el => el.getBoundingClientRect().bottom >= top);
      if (next) index = Number(next.closest(".diffRow").dataset.index);
    }
  }
  if (index < 0) index = diffLines.findIndex(([, line]) => line?.source);
  if (index >= 0) focusRow(index, true);
  else displayLocation(null);
}

function findSource({file, line}) {
  if ($("followSource").hidden) return;
  $("searchSide").value = "source";
  $("needle").value = file + ":L" + line;
  setSearch(true);
  if (!searchMatches.length) {
    displayLocation(null);
    announce("FXC attributed no instruction to this line.");
  }
}

function initSource() {
  $("followSource").onclick = () => setSource(!followSource);
  $("sourceClose").onclick = () => {
    setSource(false);
    $("diffCode").focus({preventScroll: true});
  };
  function step(direction) {
    const {index, group} = activeLocation;
    jumpToWord("rebuilt", group[(index + group.length + direction) % group.length]);
  }
  $("sourcePrevious").onclick = () => step(-1);
  $("sourceNext").onclick = () => step(1);
  $("sourceOpen").onclick = $("sourceShared").onclick = e => {
    if (!activeLocation || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    // Back should return to this exact operation, including folded listings.
    const {file, line, offset} = activeLocation;
    history.replaceState(null, "", "#" + current.id + diffBase() + "/rebuilt/" + offset);
    const shared = e.currentTarget === $("sourceShared") && otherSource(false, file, line);
    if (shared) navigate(current, sharedTab(current) + shared.file, shared.line);
    else navigate(current, file, line);
  };
}

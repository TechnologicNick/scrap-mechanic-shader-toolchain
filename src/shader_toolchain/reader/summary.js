"use strict";

let swapIndex = {lines: [], sites: {}};
function loadShaderSwaps(data) { swapIndex = data; }

function swapGroups(rows, rule, filter, index = swapIndex) {
  const groups = new Map(), variants = new Set();
  const missing = ["Original instruction", "Rebuilt instruction without an FXC location", "Join"];
  let total = 0, mapped = 0;
  for (const row of rows) {
    for (const [op, line, count, value] of index.sites[row.id] || []) {
      if (rule && rule !== "symmetric-" + op) continue;
      const source = line < 0 ? missing[-1 - line] : index.lines[line];
      const name = row.source_name;
      if (filter && !(name + " " + op + " " + source).toLowerCase().includes(filter)) continue;
      const key = name + "/" + op + "/" + line;
      if (!groups.has(key)) groups.set(key, {name, op, line, source, count: 0, examples: []});
      const group = groups.get(key);
      group.count += count;
      group.examples.push({id: row.id, stage: row.stage, count, value});
      variants.add(row.id);
      total += count;
      if (line >= 0) mapped += count;
    }
  }
  return {groups: [...groups.values()], variants: variants.size, total, mapped};
}

function swapTable(table, rows, rule, filter, count) {
  const result = swapGroups(rows, rule, filter);
  const {groups, variants, total, mapped} = result;
  $("summaryStats").textContent = count(total) + " scalar equations  ·  " + count(mapped)
    + " mapped to HLSL  ·  " + count(variants) + " variants  ·  " + count(groups.length) + " groups";
  table.replaceChildren();
  const head = table.createTHead().insertRow();
  const body = table.createTBody();
  function link(parent, text, sample) {
    const a = document.createElement("a");
    a.textContent = text;
    a.href = "#" + sample.id + "/diff/premise/" + sample.value;
    a.title = "Inspect " + sample.value + " in " + sample.id;
    a.onclick = e => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      e.preventDefault();
      $("proofSummary").close();
      if (location.hash !== a.hash) history.pushState(null, "", a.hash);
      navigate(shaders.get(sample.id), DIFF, 0, true);
    };
    parent.append(a);
  }
  const columns = ["Module", "Op", "FXC source line", "Variants", "Equations"];
  const value = (g, key) => [g.name, g.op, g.source, g.examples.length, g.count][key];
  let sort = 4, ascending = false;
  function fill() {
    body.replaceChildren();
    for (const [i, th] of [...head.children].entries()) {
      th.firstChild.textContent = columns[i] + (i !== sort ? "" : ascending ? " ↑" : " ↓");
      if (i === sort) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    }
    groups.sort((a, b) => {
      const x = value(a, sort), y = value(b, sort);
      const order = sort < 3 ? x.localeCompare(y) : x - y;
      return (ascending ? order : -order) || b.count - a.count || a.name.localeCompare(b.name);
    });
    for (const group of groups) {
      const tr = body.insertRow();
      const name = document.createElement("th");
      name.scope = "row";
      name.textContent = group.name;
      tr.append(name);
      tr.insertCell().textContent = group.op;
      const source = tr.insertCell();
      source.className = group.line < 0 ? "unmapped" : "attributed";
      const examples = group.examples;
      link(source, group.source, examples[0]);
      const choices = tr.insertCell();
      if (examples.length === 1) choices.textContent = "1";
      else {
        const toggle = button(count(examples.length), () => {
          const current = toggle.ariaExpanded === "true";
          toggle.ariaExpanded = String(!current);
          if (current) {
            source.querySelector(".examples").remove();
            return;
          }
          const list = document.createElement("div");
          list.className = "examples";
          for (const sample of examples) {
            link(list, sample.stage + " · " + sample.id + " · " + count(sample.count), sample);
          }
          source.append(list);
        });
        toggle.ariaExpanded = "false";
        toggle.title = "List these variants and their equation counts";
        choices.append(toggle);
      }
      tr.insertCell().textContent = count(group.count);
    }
    table.parentElement.scrollTop = 0;
  }
  columns.forEach((name, i) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.append(button(name, () => {
      ascending = sort === i ? !ascending : i < 3;
      sort = i;
      fill();
    }));
    head.append(th);
  });
  fill();
}

function summaryRows(rows, field, ascending) {
  const groups = new Map();
  for (const row of rows) {
    const name = row.source_name;
    if (!groups.has(name)) groups.set(name, {name, total: 0});
    const group = groups.get(name);
    group.total++;
    group[row.validation] = (group[row.validation] || 0) + 1;
  }
  return [...groups.values()].sort((a, b) => {
    const order = field === "name" ? a.name.localeCompare(b.name) : (a[field] || 0) - (b[field] || 0);
    return (ascending ? order : -order) || a.name.localeCompare(b.name);
  });
}

function initSummary() {
  const dialog = $("proofSummary"), table = $("summaryTable");
  const law = $("summaryLaw"), selectedStage = $("summaryStage"), query = $("summaryQuery");
  const mode = $("summaryMode");
  mode.querySelector('[value="devices"]').hidden = !deviceProbes;
  mode.querySelector('[value="glass"]').hidden = !glassProbe;
  const names = {
    name: "Module", total: "Variants", "dxbc-exact": "Identical DXBC",
    "program-exact": "Same program", proved: "Proved in model", conditional: "Conditional",
  };
  const count = n => n.toLocaleString("en-US");
  let sort = "total", ascending = false;

  function open(name, result) {
    unpin();
    clearFilters();
    restoredView = mode.value.endsWith("restored");
    packedView = mode.value.startsWith("packed");
    if (packedView) $("diffMode").value = "container";
    else if ($("diffMode").value === "packing") $("diffMode").value = "asm";
    $("module").value = name;
    stage = selectedStage.value;
    $("query").value = restoredView ? "" : law.value;
    searchResults();
    $("validation").value = result;
    searchResults();
    dialog.close();
    if (results.length) navigate(results[0], DIFF);
  }

  function render() {
    const swaps = mode.value === "swaps", glass = mode.value === "glass";
    const probes = mode.value === "devices" || glass;
    const ordered = mode.value.endsWith("restored"), packed = mode.value.startsWith("packed");
    $("moduleHint").hidden = swaps || probes || ordered || packed;
    $("orderHint").hidden = !ordered || packed;
    $("packingHint").hidden = !packed;
    $("swapHint").hidden = !swaps;
    $("probeTable").hidden = !probes;
    $("probeHint").hidden = mode.value !== "devices";
    $("glassHint").hidden = !glass;
    table.hidden = query.hidden = selectedStage.hidden = probes;
    law.hidden = probes || ordered;
    $("proofReport").hidden = $("offlineInfo").hidden = probes;
    if (glass) {
      $("summaryTitle").textContent = "Glass alpha · main_part";
      $("summaryStats").textContent = glassProbe.selector.slice(10) + " · " +
        Object.entries(glassProbe.devices).map(([name, row]) =>
          (name === "warp" ? "WARP" : row.adapter) + " · " + count(row.differences.fxc) +
          " / " + count(row.cases.length * 512) + " raw FXC words differ").join("  |  ");
      $("probeTable").parentElement.scrollTop = 0;
      renderGlass($("probeTable"));
      return;
    }
    if (probes) {
      $("summaryTitle").textContent = "Device probes";
      $("summaryStats").textContent = Object.entries(deviceProbes.devices).map(([name, row]) =>
        (name === "warp" ? "WARP" : row.adapter) + " · " + count(row.differing) + " / " +
        count(row.cases) + " results differ").join("  |  ");
      $("probeTable").parentElement.scrollTop = 0;
      renderDeviceProbes($("probeTable"));
      return;
    }
    $("summaryTitle").textContent = swaps ? "Operand swaps by source line"
      : packed ? (ordered ? "Packed ordered shaders" : "Packed FXC shaders")
      : ordered ? "Validation after restoring operand order" : "Validation by module";
    query.placeholder = swaps ? "Find module or HLSL" : "Find module";
    query.setAttribute("aria-label", query.placeholder);
    table.setAttribute("aria-label", $("summaryTitle").textContent);
    table.classList.toggle("swapTable", swaps);
    const filter = query.value.trim().toLowerCase();
    const scope = variants.filter(row => (swaps || row.source_name.toLowerCase().includes(filter))
      && (!selectedStage.value || row.stage === selectedStage.value));
    const premises = scope.flatMap(row => row.assumptions.map(assumption => ({assumption})));
    choices(law, counts(premises, "assumption"), "All arithmetic rules", item => item.replace("symmetric-", "Swap "));
    if (swaps) return swapTable(table, scope, law.value, filter, count);
    const rows = scope.filter(row => ordered || !law.value || row.assumptions.includes(law.value)).map(row => {
      const result = ordered && row.restored || row;
      return {...row, validation: activeValidation(row, ordered, packed),
        obligations: result.obligations, crossChecked: result.crossChecked};
    });
    const totals = counts(rows, "validation");
    const groups = summaryRows(rows, sort, ascending);
    const columns = ["name", "total", ...Object.keys(verdicts).filter(key => totals.has(key))];
    const stats = [count(groups.length) + (groups.length === 1 ? " module" : " modules"),
      count(rows.length) + (rows.length === 1 ? " variant" : " variants")];
    if (packed) stats.push(count(totals.get("dxbc-exact") || 0) + " byte-identical after packing");
    if (ordered) {
      const changes = rows.map(r => r.restored).filter(Boolean);
      stats.push(count(changes.length) + " changed binaries",
        count(changes.reduce((n, r) => n + r.instructions, 0)) + " reordered instructions",
        count(changes.reduce((n, r) => n + r.splits, 0)) + " vector splits");
    }
    if (rows.some(row => row.obligations)) {
      const proven = rows.filter(row => ["proved", "conditional"].includes(row.validation));
      const total = field => count(proven.reduce((n, row) => n + row[field], 0));
      stats.push(total("obligations") + " obligations proved", total("loops") + " loops");
      const checked = proven.filter(r => r.crossChecked).length;
      if (checked) stats.push(count(checked) + " cvc5 proofs checked");
    }
    $("summaryStats").textContent = stats.join("  ·  ");
    table.replaceChildren();
    const header = table.createTHead().insertRow();
    const body = table.createTBody();
    for (const key of columns) {
      const th = document.createElement("th");
      th.scope = "col";
      const active = sort === key;
      if (active) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      const title = names[key] || verdicts[key];
      const b = button(title + (active ? ascending ? " ↑" : " ↓" : ""), () => {
        ascending = active ? !ascending : key === "name";
        sort = key;
        render();
        table.querySelector("th[aria-sort] button")?.focus({preventScroll: true});
      });
      b.title = "Sort by " + title;
      th.append(b);
      header.append(th);
    }
    function addRow(group, summary) {
      const tr = body.insertRow();
      const th = document.createElement("th");
      th.scope = "row";
      for (const [i, part] of group.name.split("_").entries()) {
        if (i) th.append("_", document.createElement("wbr"));
        th.append(part);
      }
      tr.append(th);
      for (const key of columns.slice(1)) {
        const td = tr.insertCell();
        if (!group[key]) {
          td.className = "absent";
          td.textContent = "–";
        } else if (summary) {
          td.textContent = count(group[key]);
        } else {
          const b = button(count(group[key]), () => open(group.name, key === "total" ? "" : key));
          b.setAttribute("aria-label", group.name + " · " + (names[key] || verdicts[key]) + " · " + group[key]);
          td.append(b);
        }
        if (group[key] && key !== "total") td.dataset.result = key;
      }
    }
    addRow({name: "Selection", total: rows.length, ...Object.fromEntries(totals)}, true);
    for (const group of groups) addRow(group, false);
    table.parentElement.scrollTop = 0;
  }
  $("openSummary").onclick = () => {
    mode.querySelector('[value="swaps"]').disabled = !Object.keys(swapIndex.sites).length;
    render();
    dialog.showModal();
    if (query.hidden) mode.focus();
    else query.select();
  };
  $("closeSummary").onclick = () => dialog.close();
  query.oninput = mode.onchange = selectedStage.onchange = law.onchange = render;
}

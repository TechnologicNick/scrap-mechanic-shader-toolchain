"use strict";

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
  const names = {
    name: "Module", total: "Variants", "dxbc-exact": "Identical DXBC",
    "program-exact": "Same program", proved: "Proved in model", conditional: "Conditional",
  };
  const count = n => n.toLocaleString("en-US");
  let sort = "total", ascending = false;

  function open(name, result) {
    unpin();
    clearFilters();
    $("module").value = name;
    stage = selectedStage.value;
    $("query").value = law.value;
    searchResults();
    $("validation").value = result;
    searchResults();
    dialog.close();
    if (results.length) navigate(results[0], DIFF);
  }

  function render() {
    const filter = query.value.trim().toLowerCase();
    const scope = variants.filter(row => row.source_name.toLowerCase().includes(filter)
      && (!selectedStage.value || row.stage === selectedStage.value));
    const premises = scope.flatMap(row => row.assumptions.map(assumption => ({assumption})));
    choices(law, counts(premises, "assumption"), "All arithmetic rules", item => item.replace("symmetric-", "Swap "));
    const rows = scope.filter(row => !law.value || row.assumptions.includes(law.value));
    const totals = counts(rows, "validation");
    const groups = summaryRows(rows, sort, ascending);
    const columns = ["name", "total", ...Object.keys(verdicts).filter(key => totals.has(key))];
    const stats = [count(groups.length) + (groups.length === 1 ? " module" : " modules"),
      count(rows.length) + (rows.length === 1 ? " variant" : " variants")];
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
    render();
    dialog.showModal();
    query.select();
  };
  $("closeSummary").onclick = () => dialog.close();
  query.oninput = selectedStage.onchange = law.onchange = render;
}

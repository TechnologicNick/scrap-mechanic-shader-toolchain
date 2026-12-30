"use strict";

// Read our generated one-definition-per-line format as text, never as code.
// SMT-LIB remains the source of truth. No separate graph can get out of sync.
function traceGraph(query) {
  const values = new Map(), goals = [], premises = [];
  let site = null;
  for (const line of query.split("\n")) {
    let m;
    if ((m = /^; (original|rebuilt) DWORD (\d+)$/.exec(line))) {
      site = {side: m[1], offset: Number(m[2])};
    } else if (line === "; join") {
      site = null;
    } else if ((m = /^\(define-fun ([vp]\d+) \(\) (?:W|Bool) (.*)\)$/.exec(line))) {
      values.set(m[1], {site, expression: m[2]});
    } else if ((m = /^\(declare-const (\$\S+) W\)$/.exec(line))) {
      const input = m[1].startsWith("$input_");
      values.set(m[1], {site: input ? null : site, expression: input ? "Shader input" : "Free word"});
    } else if ((m = /^  \(distinct (\S+) (\S+)\) ; (.+)$/.exec(line))) {
      goals.push({label: m[3], names: [m[1], m[2]]});
    } else if ((m = /^\(assert \(= (.*)\)\) ; symmetry of (\S+) at (v\d+), oriented by (v\d+)$/.exec(line))) {
      const [, equality, op, name, earlier] = m;
      premises.push({
        label: op + " · " + name + " · " + (site ? site.side + " DWORD " + site.offset : "join"),
        op, names: [earlier, name], equality: "(= " + equality + ")",
      });
    }
  }
  return {values, goals, premises};
}

function traceElement(parent, tag, text = "", cls = "") {
  const element = document.createElement(tag);
  element.className = cls;
  element.textContent = text;
  parent.append(element);
  return element;
}

function traceChoice(parent, label) {
  const select = traceElement(parent, "select");
  select.setAttribute("aria-label", label);
  return select;
}

function showTrace(op = "") {
  const graph = traceGraph(diffData.query);
  const panel = $("proofInfo");
  panel.replaceChildren();
  $("evidenceTitle").textContent = "SSA trace";
  $("evidence").classList.add("tracing");
  const controls = traceElement(panel, "div", "", "traceControls");
  traceElement(controls, "button", "← Evidence", "inspect").onclick = showEvidence;
  const kind = traceChoice(controls, "Trace type");
  const find = traceElement(controls, "input");
  find.type = "search";
  find.placeholder = "Filter labels or values";
  find.setAttribute("aria-label", find.placeholder);
  const selections = traceElement(panel, "div", "", "traceControls");
  const previous = traceElement(selections, "button", "↑");
  const list = traceChoice(selections, "Proof obligation or premise");
  const next = traceElement(selections, "button", "↓");
  const detail = traceElement(panel, "div", "", "traceDetail");
  const groups = new Map([["goals", graph.goals]]);
  kind.add(new Option("Obligations · " + graph.goals.length, "goals"));
  if (graph.premises.length) {
    kind.add(new Option("All FP premises · " + graph.premises.length, "all"));
    groups.set("all", graph.premises);
    for (const law of [...new Set(graph.premises.map(p => p.op))].sort()) {
      const group = graph.premises.filter(p => p.op === law);
      kind.add(new Option(law + " · " + group.length, law));
      groups.set(law, group);
    }
  }
  kind.value = groups.has(op) ? op : "goals";
  let matches;

  function definition(parent, name) {
    const node = graph.values.get(name);
    const head = traceElement(parent, "div", "", "traceSource");
    traceElement(head, "strong", name);
    if (!node) {
      traceElement(head, "span", "Literal");
      return;
    }
    if (node.site) {
      const {side, offset} = node.site;
      const index = diffData[side].offsets.indexOf(offset);
      const label = (side === "original" ? "Original" : "Rebuilt") + " · DWORD " + offset;
      if (index >= 0) {
        const jump = traceElement(head, "button", label + " ↗", "inspect");
        jump.onclick = () => jumpToWord(side, offset);
        const line = diffData[side].listing[index];
        if (line) traceElement(parent, "code", line.at(-1).trim(), "traceAsm");
      } else traceElement(head, "span", label);
    }
    const expression = traceElement(parent, "code", "", "formula");
    const child = traceElement(parent, "div");
    for (const piece of node.expression.split(/([^\s()]+)/)) {
      if (!graph.values.has(piece)) {
        expression.append(piece);
        continue;
      }
      const operand = traceElement(expression, "button", piece);
      operand.setAttribute("aria-expanded", "false");
      operand.onclick = () => {
        const open = operand.ariaExpanded !== "true";
        for (const b of expression.querySelectorAll("button")) b.ariaExpanded = "false";
        child.replaceChildren();
        if (open) {
          operand.ariaExpanded = "true";
          definition(child, piece);
          child.scrollIntoView({block: "nearest"});
        }
      };
    }
  }

  function display() {
    detail.replaceChildren();
    panel.scrollTop = 0;
    previous.disabled = next.disabled = matches.length <= 1;
    const row = matches[list.selectedIndex];
    if (!row) {
      traceElement(detail, "p", "No matches for this filter.");
      return;
    }
    if (row.equality) {
      traceElement(detail, "p", "This premise swaps operands at " + row.names[1] +
        ". The earlier value " + row.names[0] + " suggested the order. The proof uses the equation below.");
      traceElement(detail, "code", row.equality, "traceLaw");
    } else {
      traceElement(detail, "p", "The solver checks whether the two words can differ. The definitions include loop invariants and matched replies.");
    }
    traceElement(detail, "p", "Choose an operand to follow it. A DWORD link opens the first instruction that produced that definition.");
    const columns = traceElement(detail, "div", "", "traceColumns");
    for (const name of row.names) definition(traceElement(columns, "div"), name);
  }

  function populate() {
    const text = find.value.trim().toLowerCase();
    matches = groups.get(kind.value).filter(row => !text ||
      (row.label + " " + row.names.join(" ")).toLowerCase().includes(text));
    list.replaceChildren(...matches.map((row, i) => new Option((i + 1) + " · " + row.label, i)));
    list.disabled = !matches.length;
    display();
  }
  function move(step) {
    list.selectedIndex = (list.selectedIndex + step + matches.length) % matches.length;
    display();
  }
  previous.title = "Previous item";
  next.title = "Next item";
  previous.onclick = () => move(-1);
  next.onclick = () => move(1);
  list.onchange = display;
  kind.onchange = () => {
    find.value = "";
    populate();
  };
  find.oninput = populate;
  populate();
  kind.focus({preventScroll: true});
}

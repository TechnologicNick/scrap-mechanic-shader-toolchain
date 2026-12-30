"use strict";

// Read our generated one-definition-per-line format as text, never as code.
// SMT-LIB remains the source of truth. No separate graph can get out of sync.
function traceGraph(query) {
  const values = new Map(), goals = [], premises = [];
  let site = null, pending = null;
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
    } else if ((m = /^\(assert \(= (v\d+) (.*)\)\) ; definition$/.exec(line))) {
      const [, name, raw] = m;
      values.set(name, {site, expression: raw});
      if (pending?.names[1] === name) {
        values.get(name).oriented = pending.oriented;
        pending.equality = "(= " + raw + " " + pending.oriented + ")";
        pending = null;
      }
    } else if ((m = /^\(assert \(= (.*)\)\) ; symmetry of (\S+) at (v\d+), oriented by (v\d+)$/.exec(line))) {
      const [, equality, op, name, earlier] = m;
      premises.push({
        label: op + " · " + name + " · " + (site ? site.side + " DWORD " + site.offset : "join"),
        op, names: [earlier, name], equality: "(= " + equality + ")",
      });
      if (equality.startsWith(name + " ")) {
        pending = premises.at(-1);
        pending.oriented = equality.slice(name.length + 1);
      }
    }
  }
  // An instruction may write several scalar lanes. Only the first live
  // materialization of a shared expression has a recorded origin.
  const sites = new Map();
  for (const [name, node] of values) {
    if (!node.site) continue;
    const key = node.site.side + "/" + node.site.offset;
    if (!sites.has(key)) sites.set(key, []);
    sites.get(key).push(name);
  }
  // Older exports put the oriented expression in a define-fun. Show the
  // actual operand order even when following their definitions recursively.
  for (const {names, equality} of premises) {
    const node = values.get(names[1]);
    const raw = /^\(= (\([^()]*\)) /.exec(equality);
    if (node && raw && !node.oriented) {
      node.oriented = node.expression;
      node.expression = raw[1];
    }
  }
  return {values, goals, premises, sites};
}

function traceSite(graph, key) {
  const defined = graph.sites.get(key) || [];
  const dependent = new Set(defined);
  // Every definition precedes its uses in the replayable query. Walk
  // forward once, taking care to distinguish v1 from v10 and from literals.
  for (const [name, node] of graph.values) {
    if (dependent.has(name)) continue;
    const pieces = node.expression.split(/[\s()]+/);
    if (pieces.some(token => dependent.has(token))) dependent.add(name);
  }
  return {
    definitions: defined.map(name => ({
      names: [name], site: key,
      label: name + " · " + graph.values.get(name).expression.slice(0, 84),
    })),
    goals: graph.goals.filter(row => row.names.some(name => dependent.has(name))),
    premises: graph.premises.filter(row => row.names.some(name => dependent.has(name))),
  };
}

// Align by the *expressions* in the query, ignoring register numbers and
// scheduling. Preserve all free word identities and operand positions. A
// recorded symmetry equation lets us pair a swap AND display the raw order.
// This is a navigation aid only. The proof also covers guards, joins, effects
// and loop steps, which need not have an individual instruction to display.
function traceReferences(graph, ordered = false) {
  const field = ordered ? "orderedRefs" : "refs";
  if (graph[field]) return graph[field];
  const ids = new Map(), refs = new Map();
  for (const [name, node] of graph.values) {
    if (name.startsWith("$")) continue;
    const expr = (!ordered && node.oriented) || node.expression;
    const normalized = expr.replace(/[^\s()]+/g, tok => refs.get(tok) || tok);
    if (!ids.has(normalized)) ids.set(normalized, "e" + (ids.size + 1));
    refs.set(name, ids.get(normalized));
  }
  return graph[field] = refs;
}

// Pair the operands of *these two definitions*, not arbitrary uses in the
// shader. Preserve separate occurrences in expressions such as mad(x,x,y).
function traceLinks(refs, left, right) {
  const key = name => refs.get(name) || name;
  const available = new Map(), pairs = [[], []];
  for (let j = right.length - 1; j >= 0; --j) {
    const id = key(right[j]);
    if (!available.has(id)) available.set(id, []);
    available.get(id).push(j);
  }
  left.forEach((name, i) => {
    const j = available.get(key(name))?.pop();
    if (j === undefined) return;
    pairs[0][i] = j;
    pairs[1][j] = i;
  });
  return pairs;
}

function expressionRows(graph, data) {
  const refs = traceReferences(graph);
  const bySide = {original: [], rebuilt: []};
  const locations = {};
  for (const side of Object.keys(bySide)) {
    locations[side] = new Map(data[side].offsets.map((offset, i) => [offset, i]));
  }
  const substitute = expr => expr.replace(/[^\s()]+/g, tok => refs.get(tok) || tok);
  for (const [name, {expression, site}] of graph.values) {
    if (!site || !refs.has(name)) continue;
    const id = refs.get(name);
    const {side, offset} = site;
    const stream = data[side], i = locations[side].get(offset);
    const end = stream.offsets[i + 1] ?? stream.chunks[stream.program][1] / 4;
    const text = id + " = " + substitute(expression);
    const instruction = stream.listing[i]?.[0].trim();
    const location = name + " · DWORD " + offset + (instruction ? " · " + instruction : "");
    bySide[side].push({name, line: offset, offset, end, id, key: text, text, location});
  }
  const order = lines => lines.sort((a, b) => a.offset - b.offset);
  const pairs = order(bySide.original).map(line => [line, null]);
  const right = order(bySide.rebuilt), used = new Set();
  // Match exact operands first, then use the orientation in the SMT file.
  // Consume each occurrence once, even when many lanes have the same value.
  for (const field of ["key", "id"]) {
    const candidates = new Map();
    for (let i = right.length - 1; i >= 0; --i) {
      const line = right[i];
      if (used.has(line)) continue;
      if (!candidates.has(line[field])) candidates.set(line[field], []);
      candidates.get(line[field]).push(line);
    }
    for (const pair of pairs) {
      if (pair[1]) continue;
      const line = candidates.get(pair[0][field])?.pop();
      if (line) {
        pair[1] = line;
        used.add(line);
      }
    }
  }
  for (const line of right) if (!used.has(line)) pairs.push([null, line]);
  return pairs;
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

function showPremise(name) {
  const match = diffGraph?.premises.find(row => row.names[1] === name);
  if (!match) {
    announce("No such operand swap in this proof.");
    return;
  }
  const site = diffGraph.values.get(name)?.site;
  if (site) {
    jumpToWord(site.side, site.offset, false);
    if (site.side === "rebuilt" && fxLocations.has(site.offset)) setSource(true);
  }
  showEvidence();
  showTrace(match.op, "", name);
}

// Reported words describe one model. Keep navigation tied to the goals and
// definition sites in the actual query, just like the normal SSA trace.
function modelDifferences(graph, record) {
  if (!graph || record.status !== "inconclusive") return [];
  const titles = {
    operation: "Different operations", order: "Operands reversed", "factor-signs": "Factor signs changed",
    operand: "Different input words", leaf: "Different values", definition: "Different results",
  };
  const rows = [];
  for (const pair of record.countermodel?.differences || []) {
    if (graph.goals[pair.index]?.label !== pair.goal) continue;
    const nodes = [pair.left, pair.right];
    if (!nodes.every(n => graph.values.has(n.name) || /^#x[0-9a-f]{8}$/.test(n.name))) continue;
    const title = titles[pair.kind] || "Unequal words";
    rows.push({label: pair.goal + " · " + title, title, names: nodes.map(n => n.name), pair});
  }
  return rows;
}

function showModelWords(parent, node, other) {
  const box = traceElement(parent, "div", "", "modelWords");
  function word(label, value, changed) {
    traceElement(box, "span", label);
    traceElement(box, "code", value, changed ? "unequalWord" : "");
  }
  word("Result", node.word, true);
  node.operands.forEach(({name, word: bits}, i) => {
    word((i + 1) + " · " + name, bits, bits !== other.operands[i]?.word);
  });
}

function showTrace(op = "", site = "", selected = "", local = null) {
  const graph = diffGraph;
  const panel = $("proofInfo");
  panel.replaceChildren();
  $("evidenceTitle").textContent = "SSA trace";
  $("evidence").classList.add("tracing");
  const controls = traceElement(panel, "div", "", "traceControls");
  const back = traceElement(controls, "button", local ? "← Local check" : "← Evidence", "inspect");
  back.onclick = local ? local.back : showEvidence;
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
  const differences = modelDifferences(graph, diffData.record);
  if (differences.length) {
    kind.add(new Option("Model differences · " + differences.length, "model"));
    groups.set("model", differences);
  }
  if (site && graph.sites.has(site)) {
    const here = traceSite(graph, site);
    const label = site.replace("/", " · DWORD ");
    for (const [key, title, rows] of [
      ["site", "Definitions", here.definitions],
      ["dependent", "Dependent checks", here.goals],
      ["assumed", "Related FP premises", here.premises],
    ]) {
      if (!rows.length) continue;
      kind.add(new Option(title + " · " + rows.length, key));
      groups.set(key, rows);
    }
    $("evidenceTitle").textContent += " · " + label;
    op = "site";
  }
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
  let linked = true;
  // A local experiment can disable arbitrary premises. Follow only
  // structurally identical ordered subexpressions when tracing its result.
  const ordered = Boolean(local && graph.premises.length);
  const refs = traceReferences(graph, ordered);

  function definition(parent, name, model, peer) {
    const node = graph.values.get(name);
    const head = traceElement(parent, "div", "", "traceSource");
    const ref = !ordered && refs.get(name);
    traceElement(head, "strong", ref ? name + " · " + ref : name);
    if (model) showModelWords(parent, model, peer);
    if (!node) {
      traceElement(head, "span", "Literal");
      return [];
    }
    if (node.site) {
      const {side, offset} = node.site;
      const index = diffData[side].offsets.indexOf(offset);
      const label = (side === "original" ? "Original" : "Rebuilt") + " · DWORD " + offset;
      if (index >= 0) {
        const jump = traceElement(head, "button", label + " ↗", "inspect");
        jump.onclick = () => jumpToWord(side, offset);
        const source = side === "rebuilt" && fxLocations.get(offset);
        if (source) {
          const button = traceElement(head, "button", "HLSL · L" + source.line + " ↗", "inspect");
          button.title = fileList(current)[source.file] + "\n" + source.text.trim();
          button.onclick = () => {
            jumpToWord(side, offset);
            setSource(true);
          };
        }
        const line = diffData[side].listing[index];
        if (line) {
          traceElement(parent, "code", line.at(-1).trim(), "traceAsm");
          const names = operandNames(diffData[side], line[0]);
          if (names) traceElement(parent, "code", names, "operandNames");
        }
        if (source) traceElement(parent, "code", source.text.trim(), "traceHlsl");
      } else traceElement(head, "span", label);
    } else if (name.startsWith("$input_")) {
      const names = operandNames(diffData.original, name.slice(7));
      if (names) traceElement(parent, "code", names, "operandNames");
    }
    const expression = traceElement(parent, "code", "", "formula");
    const buttons = [];
    for (const piece of node.expression.split(/([^\s()]+)/)) {
      if (!graph.values.has(piece)) {
        expression.append(piece);
        continue;
      }
      const operand = traceElement(expression, "button", piece);
      operand.setAttribute("aria-expanded", "false");
      buttons.push(operand);
    }
    return buttons;
  }

  function path(parents, names, depth = 1, model = []) {
    const buttons = names.map((name, i) => {
      const step = traceElement(parents[i], "div", "", "traceStep");
      step.style.setProperty("--depth", depth);
      return definition(step, name, model[i], model[1 - i]);
    });
    const children = parents.map(parent => traceElement(parent, "div", "", "tracePath"));
    const paired = linked && names.length === 2;
    const links = paired && traceLinks(refs, ...buttons.map(row => row.map(b => b.textContent)));
    function clear(index) {
      for (const button of buttons[index]) button.ariaExpanded = "false";
      children[index].replaceChildren();
    }
    buttons.forEach((row, i) => row.forEach((operand, j) => {
      const peer = paired && buttons[1 - i][links[i][j]];
      if (peer) {
        operand.title = "Follow with " + peer.textContent;
        operand.onmouseenter = operand.onfocus = () => peer.classList.add("tracePeer");
        operand.onmouseleave = operand.onblur = () => peer.classList.remove("tracePeer");
      }
      operand.onclick = () => {
        const open = operand.ariaExpanded !== "true";
        clear(i);
        if (paired) clear(1 - i);
        if (!open) return;
        operand.ariaExpanded = "true";
        if (peer) {
          peer.ariaExpanded = "true";
          const pair = i ? [peer, operand] : [operand, peer];
          path(children, pair.map(b => b.textContent), depth + 1);
        } else path([children[i]], [operand.textContent], depth + 1);
        children[peer ? 1 : i].firstElementChild.scrollIntoView({block: "nearest"});
      };
    }));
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
    if (row.pair) {
      const {steps, index} = row.pair;
      traceElement(detail, "strong", row.title);
      traceElement(detail, "p", "Followed " + steps + (steps === 1 ? " step" : " steps") +
        " from " + row.pair.goal + " through unequal values in one solver model. " +
        "Highlighted words differ at the same operand position. A real device may behave differently.");
      const actions = traceElement(detail, "div", "", "traceLink");
      const jump = traceElement(actions, "button", "Show failing obligation");
      jump.onclick = () => {
        kind.value = "goals";
        find.value = "";
        populate();
        list.selectedIndex = index;
        display();
        list.focus({preventScroll: true});
      };
      const link = traceElement(actions, "a", "Link to difference", "inspect");
      link.href = "#" + current.id + "/diff/model/" + (index + 1);
    } else if (row.site) {
      traceElement(detail, "p", "These definitions first appear at this instruction. Choose Dependent checks to see which proof obligations use them. A dependency can be masked by a branch.");
    } else if (row.equality) {
      traceElement(detail, "p", "This premise swaps operands at " + row.names[1] +
        ". The earlier value " + row.names[0] + " suggested the order. The proof uses the equation below.");
      traceElement(detail, "code", row.equality, "traceLaw");
      if (diffData.record.status === "conditional" && row.oriented) {
        const name = row.names[1];
        const omit = traceElement(detail, "button", "Check without " + name, "inspect omitSwap");
        omit.title = "Restore the original operands here and leave all other premises enabled.";
        omit.onclick = () => showLocalCheck(new Set([name]), -1, row);
        if (glassProbes.get(current.selector)?.premise === name) {
          traceElement(detail, "button", "View captured pixels", "inspect").onclick = openGlass;
        }
      }
    } else {
      traceElement(detail, "p", "The solver checks whether the two words can differ. The definitions include loop invariants and matched replies.");
    }
    if (row.names.length === 2) {
      const controls = traceElement(detail, "div", "", "traceLink");
      const link = traceElement(controls, "button", "Link operands");
      link.setAttribute("aria-pressed", String(linked));
      link.onclick = () => {
        linked = !linked;
        display();
        detail.querySelector(".traceLink button").focus({preventScroll: true});
      };
      const hint = !linked ? "Follow each side independently." : ordered ?
        "Follow identical ordered expressions together. Disabled rules cannot link operands." :
        "Follow matching expressions on both sides. IDs use the saved query" +
          (graph.premises.length ? " including its FP premises." : ".");
      traceElement(controls, "span", hint);
    } else traceElement(detail, "p", "Choose an operand to follow it. A DWORD link opens its first instruction.");
    const columns = traceElement(detail, "div", "", row.site ? "traceSingle" : "traceColumns");
    columns.classList.toggle("linked", linked && row.names.length === 2);
    path(row.names.map(() => traceElement(columns, "div", "", "tracePath")), row.names, 1,
      row.pair ? [row.pair.left, row.pair.right] : []);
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
  if (local) {
    list.selectedIndex = local.index;
    display();
  } else if (selected) {
    const index = matches.findIndex(row => row.pair ?
      row.pair.index + 1 === selected : row.names[row.equality ? 1 : 0] === selected);
    if (index >= 0) {
      list.selectedIndex = index;
      display();
    }
  }
  kind.focus({preventScroll: true});
}

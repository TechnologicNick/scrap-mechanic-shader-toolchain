"use strict";

// Keep the exported result unchanged. Disabling a premise only changes the
// local proof attempt. Each attempt starts from the original SMT-LIB.
async function showLocalCheck(disabled = new Set(), selected = -1, premise = null) {
  const snapshot = diffData, panel = $("proofInfo");
  const binary = snapshot.record.program_exact;
  $("evidenceTitle").textContent = binary ? "Local byte comparison" : "Local proof check";
  $("evidence").classList.toggle("tracing", !binary);
  panel.replaceChildren();
  panel.scrollTop = 0;
  const root = traceElement(panel, "div", "", "localProof");
  const header = traceElement(root, "div", "", "traceControls");
  const site = premise?.names[1];
  const back = traceElement(header, "button", site ? "← Swap " + site : "← Evidence", "inspect");
  back.onclick = site ? () => showTrace(premise.op, "", site) : showEvidence;
  back.focus({preventScroll: true});
  const integrity = traceElement(header, "span", "Checking the saved binaries…");
  let proof, shared;
  try {
    shared = await verifyDisplayedInputs(moduleData, current, rawDiff);
    proof = snapshot.record.operand_order ? await checkRestoredSnapshot(rawDiff) : await checkShaderSnapshot(snapshot);
    if (!root.isConnected) return;
    if (!binary && proof.goals.length !== diffGraph.goals.length) throw new Error("Trace length mismatch");
  } catch (error) {
    integrity.textContent = "Local check unavailable";
    traceElement(root, "p", error.message, "openCheck");
    return;
  }
  integrity.textContent = "✓ SHA-256 fingerprints match the record";
  integrity.className = "closedCheck";
  traceElement(root, "p", shared
    ? "✓ Expanded the displayed standalone and shared HLSL. Both match their saved FXC inputs."
    : "✓ Expanded the displayed standalone HLSL. It matches the saved FXC input.");
  if (cacheEntry()) {
    const entry = cacheEntry().record;
    traceElement(root, "p", "✓ Checked the packed shader against the compiler output. " +
      packingDescription(entry) + (entry.packed_matches_original ?
      " All " + packedCode.bytes.length.toLocaleString("en-US") + " packed bytes match the original." : ""));
  }
  if (snapshot.record.operand_order) {
    const plan = snapshot.record.operand_order;
    traceElement(root, "p", "✓ Checked the raw FXC proof and verified every token change across " +
      plan.swaps.length + " reordered instructions, including " + plan.splits + " splits.");
  }
  if (binary) {
    const unit = proof.exact ? "DXBC" : "program";
    traceElement(root, "strong", "All " + proof.checkedBytes.toLocaleString("en-US") + " " + unit + " bytes match.");
    if (!proof.exact) {
      traceElement(root, "p", snapshot.record.changed_chunks.length ?
        "Different chunks before packing · " + snapshot.record.changed_chunks.join(", ") :
        "The container layout differs. All chunk contents match.");
    }
    traceElement(root, "p", "The browser compared the two saved binaries and checked the interface chunks. Use replay to recompile the HLSL.");
    return;
  }

  const summary = traceElement(root, "strong", "", "localCount");
  summary.setAttribute("role", "status");
  const translation = proof.translation;
  const format = n => n.toLocaleString("en-US");
  if (proof.layout) traceElement(root, "p", "✓ Checked register changes. " + registerSummary(proof.layout));
  traceElement(root, "p", "✓ Reconstructed the ordered checks from " +
    format(translation.original) + " original and " + format(translation.rebuilt) +
    " rebuilt instructions. All match the saved formula.");
  const description = traceElement(root, "p");
  const toggles = new Map(), ops = [...proof.laws.keys()].sort();
  let download;
  if (ops.length) {
    const group = traceElement(root, "div", "", "localChoices");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Allowed operand swaps");
    traceElement(group, "span", site ? "Allow this swap" : "Allow swaps");
    for (const key of site ? [site] : ops) {
      const op = site ? premise.op : key;
      const button = traceElement(group, "button", op + " · " + (site || proof.laws.get(op)));
      button.setAttribute("aria-label", site ? "Allow swap at " + site : "Allow " + op + " swaps");
      button.title = explainLaw("symmetric-" + op);
      button.onclick = () => {
        if (disabled.has(key)) disabled.delete(key);
        else disabled.add(key);
        run();
      };
      toggles.set(key, button);
    }
    if (site) {
      traceElement(group, "button", "Group by operation", "inspect").onclick = () => showLocalCheck();
      traceElement(root, "p", "Only " + site + " changes here. All other equations stay enabled.");
      traceElement(root, "code", premise.equality, "traceLaw");
    } else {
      traceElement(group, "button", "All", "inspect").onclick = () => { disabled.clear(); run(); };
      traceElement(group, "button", "None", "inspect").onclick = () => { disabled = new Set(ops); run(); };
      traceElement(root, "p", "Each number counts swap equations in the formula. Turn one operation off to restore its DXBC order. To test a single equation, open an FP premise in Trace SSA.");
    }
    download = traceElement(group, "button", "Selected SMT-LIB ↓", "inspect downloadSelection");
    download.title = "Save a separate query with the disabled swaps removed. The evidence below stays unchanged.";
  }

  const details = traceElement(root, "details");
  traceElement(details, "summary", "How this check works");
  traceElement(details, "p", "The browser decodes the DXBC itself. It reconstructs the outputs, control flow and resource accesses, then matches them to the ordered formula with all arithmetic swaps removed. Loop invariants must have both an initial and a preservation check.");
  traceElement(details, "p", format(translation.outputs) + " output lanes · " +
    format(translation.sites) + " event and quad sites · " + format(translation.loops) +
    " loops · " + format(translation.invariants) + " invariants");
  traceElement(details, "p", "The browser checks each enabled operand swap, then applies exact bit and Boolean identities. Equal expressions get the same ID. When both sides of a check have the same ID, they agree for every input under the selected assumptions.");
  traceElement(details, "p", "This checks the two saved binaries under the shared instruction model. Use replay to recompile the HLSL, verify its origin against your corpus and check the FP32 laws.");
  const stats = traceElement(details, "p");
  const rewrites = traceElement(details, "dl");
  const heading = traceElement(root, "h3");
  const goals = traceElement(root, "div", "", "localGoals");
  function run() {
    const result = disabled.size ? checkShaderQuery(snapshot.query, disabled) : proof;
    const total = result.goals.length;
    const open = result.goals.filter(item => !item.proved).length;
    summary.textContent = (total - open) + " / " + total + " obligations proved locally";
    summary.className = "localCount " + (open ? "openCheck" : "closedCheck");
    const count = site ? diffGraph.premises.length - disabled.size : ops.length - disabled.size;
    description.textContent = open
      ? open + (open === 1 ? " check remains" : " checks remain") +
        " open under this selection. An open check alone cannot show a difference on a GPU."
      : count ? "All checks follow under the enabled arithmetic assumptions."
        : "All checks follow with floating-point operands in DXBC order.";
    for (const [op, button] of toggles) button.setAttribute("aria-pressed", String(!disabled.has(op)));
    if (download) {
      download.hidden = !result.selection;
      download.onclick = () => {
        const link = document.createElement("a");
        link.download = current.id + "-without-" + [...disabled].sort().join("-") + ".smt2";
        link.href = URL.createObjectURL(new Blob([result.selection], {type: "text/plain"}));
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      };
    }
    stats.textContent = result.definitions.toLocaleString("en-US") + " definitions · " +
      result.terms.toLocaleString("en-US") + " distinct terms";
    rewrites.replaceChildren();
    rewrites.hidden = !result.rules.size;
    for (const [rule, n] of result.rules) {
      traceElement(rewrites, "dt", rule);
      traceElement(rewrites, "dd", n.toLocaleString("en-US"));
    }
    heading.textContent = open ? "Trace obligations · Open checks first" : "Trace obligations";
    goals.replaceChildren();
    const rows = result.goals.map((goal, i) => ({...goal, i}));
    for (const row of rows.sort((a, b) => a.proved - b.proved)) {
      const button = traceElement(goals, "button");
      button.dataset.index = row.i;
      traceElement(button, "span", row.proved ? "Proved" : "Open", row.proved ? "closedCheck" : "openCheck");
      traceElement(button, "span", row.label);
      traceElement(button, "code", row.names.join(" = ") + " ↗");
      button.onclick = () => showTrace("goals", "", "", {
        index: row.i, back: () => showLocalCheck(disabled, row.i, premise),
      });
    }
  }
  run();
  if (selected >= 0) goals.querySelector('[data-index="' + selected + '"]')?.focus();
}

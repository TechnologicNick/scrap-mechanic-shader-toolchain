#!/usr/bin/env node
"use strict";

// Run with a trusted copy of the reader scripts. Read exports as data.
// No FXC, Python, Windows installation or external npm packages are needed.
const fs = require("node:fs");
const path = require("node:path");
const zlib = require("node:zlib");
const assert = require("node:assert/strict");
const {checkShaderSnapshot, checkShaderQuery, checkRestoredSnapshot} = require("./check.js");
globalThis.crypto ??= require("node:crypto").webcrypto;

function json(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

// Expand only the quoted includes emitted by the standalone exporter.
// Validate the real paths before opening any source from the index.
function expand(root, file, stack = new Set()) {
  const resolved = fs.realpathSync(file);
  const relative = path.relative(root, resolved);
  assert.ok(!path.isAbsolute(relative) && !relative.startsWith("..") &&
    /\.(h|hlsl|hlsli)$/i.test(relative) && !stack.has(resolved), "Invalid source path or cyclic include");
  stack.add(resolved);
  const text = fs.readFileSync(resolved, "utf8").replace(/\r\n?/g, "\n");
  const input = text.replace(/^\s*#include\s+"([^"]+)"\s*$/gm, (_, name) =>
    expand(root, path.resolve(path.dirname(resolved), name), stack).trimEnd());
  stack.delete(resolved);
  return input;
}

function* snapshots(target) {
  if (fs.statSync(target).isFile()) {
    yield json(target);
    return;
  }
  const report = json(path.join(target, "proofs.json"));
  const {format_version, summary, shaders} = report;
  const entries = json(path.join(target, "index.json")).shaders;
  assert.equal(format_version, 1, "Unknown proof format");
  const root = fs.realpathSync(target);
  const selectors = new Map(entries.map(row => [row.selector, row]));
  assert.ok(selectors.size && selectors.size === entries.length, "Empty index or duplicate selector");
  assert.equal(summary.variants, shaders.length, "Report count mismatch");
  for (const record of shaders) {
    const selector = record.selector;
    const entry = selectors.get(selector);
    assert.ok(/^SM_SHADER_[0-9A-F]{16}$/.test(selector) && entry, "Unexpected shader in report");
    selectors.delete(selector);
    for (const key of ["source_name", "stage", "entry_point", "defines", "bundle_index"]) {
      assert.deepEqual(entry[key], record[key], selector + " changed " + key);
    }
    if (entry.dxbc_sha256) assert.equal(entry.dxbc_sha256, record.original_sha256);
    const id = selector.slice(10);
    const file = path.join(target, "_reader", "diff", id + ".js");
    const script = fs.readFileSync(file, "utf8").trim();
    const prefix = "loadShaderDiff(";
    assert.ok(script.startsWith(prefix) && script.endsWith(");"), "Invalid payload for " + id);
    const data = JSON.parse(script.slice(prefix.length, -2));
    assert.equal(data.id, id, "Wrong selector");
    const raw = zlib.gunzipSync(Buffer.from(data.gzip, "base64"), {maxOutputLength: 64 * 1024 * 1024});
    const snapshot = JSON.parse(raw.toString("utf8"));
    assert.deepEqual(snapshot.record, record, "Report differs from " + id);
    for (const [key, table, hash] of [
      ["fxc", "packing", "rebuilt_cache_sha256"],
      ["restored", "restored_packing", "restored_cache_sha256"],
    ]) {
      const capture = snapshot.packing?.[key];
      assert.equal(!!capture, !!report[table], "Missing cache capture for " + id);
      if (capture) {
        assert.deepEqual(capture.record, report[table][selector], "Packing record differs from " + id);
        assert.equal(capture.cache_sha256, summary[hash], "Cache fingerprint differs from " + id);
      }
    }
    assert.ok(expand(root, path.resolve(root, entry.source)) === snapshot.input,
      selector + " exported HLSL changed after validation");
    yield snapshot;
  }
  assert.equal(selectors.size, 0, "Missing proof records");
}

async function main(args) {
  const ordered = args.includes("--ordered-only");
  const restored = args.includes("--restored");
  const targets = args.filter(a => a !== "--ordered-only" && a !== "--restored");
  if (targets.length !== 1 || targets[0].startsWith("-")) {
    throw new Error("Usage: node check-library.js [--ordered-only] [--restored] <library-directory | replay-bundle.json>");
  }
  const summary = {snapshots: 0, exact: 0, program: 0, proved: 0, conditional: 0,
    unresolved: 0, translations: 0, instructions: 0, obligations: 0, open: 0};
  if (restored) Object.assign(summary, {restored: 0, reorderedInstructions: 0, splits: 0});
  for (const data of snapshots(targets[0])) {
    ++summary.snapshots;
    try {
      const result = restored ? await checkRestoredSnapshot(data) : await checkShaderSnapshot(data);
      for (const [key, entry] of Object.entries(data.packing || {})) {
        const name = key === "fxc" ? "packed" : "restoredPacked";
        summary[name] = (summary[name] || 0) + 1;
        const full = name + "Exact";
        summary[full] = (summary[full] || 0) + Number(entry.record.packed_matches_original);
      }
      if (restored && data.restored) {
        ++summary.restored;
        const plan = data.record.restored.operand_order;
        summary.reorderedInstructions += plan.swaps.length;
        summary.splits += plan.splits;
      }
      if (result.checkedBytes) {
        ++summary[result.exact ? "exact" : "program"];
        continue;
      }
      ++summary.translations;
      summary.instructions += result.translation.original + result.translation.rebuilt;
      const proof = ordered && result.laws.size
        ? checkShaderQuery(data.query, new Set(result.laws.keys())) : result;
      summary.obligations += proof.goals.length;
      const open = proof.goals.filter(g => !g.proved);
      summary.open += open.length;
      if (open.length) throw new Error(open.length + " checks open, including " + open[0].label);
      ++summary[ordered || !proof.laws.size ? "proved" : "conditional"];
    } catch (error) {
      ++summary.unresolved;
      console.error(data.record?.selector || "Unknown snapshot", error.message);
    }
  }
  console.log(JSON.stringify(summary, null, 2));
  if (summary.unresolved) process.exitCode = 2;
}

main(process.argv.slice(2)).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

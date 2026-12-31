#!/usr/bin/env node
"use strict";

// Run with a trusted copy of the reader scripts. Read exports as data.
// No FXC, Python, Windows installation or external npm packages are needed.
const fs = require("node:fs");
const path = require("node:path");
const zlib = require("node:zlib");
const assert = require("node:assert/strict");
const {parseArgs} = require("node:util");
const {createHash} = require("node:crypto");
const {checkShaderSnapshot, checkShaderQuery, checkRestoredSnapshot, verifyDisplayedInputs} = require("./check.js");
globalThis.crypto ??= require("node:crypto").webcrypto;

function json(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

function payload(file, name) {
  const script = fs.readFileSync(file, "utf8").trim(), prefix = name + "(";
  assert.ok(script.startsWith(prefix) && script.endsWith(");"), "Invalid payload for " + file);
  return JSON.parse(script.slice(prefix.length, -2));
}

function local(root, file, pattern) {
  const resolved = fs.realpathSync(file);
  const relative = path.relative(root, resolved);
  assert.ok(!path.isAbsolute(relative) && !relative.startsWith("..") &&
    pattern.test(relative), "Invalid local path " + file);
  return resolved;
}

function descriptor(row, record) {
  for (const key of ["source_name", "stage", "entry_point", "defines", "bundle_index"]) {
    assert.deepEqual(row[key], record[key], record.selector + " changed " + key);
  }
}

// An independently supplied corpus anchors the original and the selector.
// Check the actual files even if the embedded and manifest digests agree.
function reference(folder, summary) {
  const root = fs.realpathSync(folder);
  const entries = json(path.join(root, "manifest.json")).shaders;
  const pending = new Map(entries.map(row => [row.selector, row]));
  assert.ok(pending.size && pending.size === entries.length && entries.every(row =>
    /^SM_SHADER_[0-9A-F]{16}$/.test(row.selector)), "Invalid or duplicate corpus selector");
  summary.referenceVariants = entries.length;
  summary.matchedCorpus = 0;
  return ({record, original}) => {
    const row = pending.get(record.selector);
    assert.ok(row, "Shader absent from reference corpus " + record.selector);
    descriptor(row, record);
    const profile = {vertex: "vs_5_0", pixel: "ps_5_0", compute: "cs_5_0"}[row.stage];
    const unoptimized = row.stage === "vertex" && row.defines.includes("VS_SKIP_OPTIMIZATION");
    assert.ok(profile && record.profile === profile && record.compiler_flags ===
      "/Ges /WX " + (unoptimized ? "/Od" : "/O3"), record.selector + " differs from corpus flags");
    const file = local(path.join(root, "dxbc"), path.resolve(root, row.dxbc_path), /\.dxbc$/i);
    const bytes = fs.readFileSync(file);
    assert.ok(createHash("sha256").update(bytes).digest("hex") === row.dxbc_sha256 &&
      bytes.equals(Buffer.from(original.binary, "base64")), record.selector + " differs from corpus DXBC");
    pending.delete(record.selector);
    ++summary.matchedCorpus;
    summary.completeSelection = !pending.size;
  };
}

// Expand only the quoted includes emitted by the standalone exporter.
// Validate the real paths before opening any source from the index.
function expand(root, file, files, stack = new Set()) {
  const resolved = local(root, file, /\.(h|hlsl|hlsli)$/i);
  assert.ok(!stack.has(resolved), "Cyclic include");
  stack.add(resolved);
  const text = fs.readFileSync(resolved, "utf8").replace(/\r\n?/g, "\n");
  files.set(path.relative(root, resolved).split(path.sep).join("/"), text);
  const input = text.replace(/^\s*#include\s+"([^"]+)"\s*$/gm, (_, name) =>
    expand(root, path.resolve(path.dirname(resolved), name), files, stack).trimEnd());
  stack.delete(resolved);
  return input;
}

// The reader displays interned lines, separate from the on-disk files and
// the expanded compiler input. Verify the three representations agree.
function displayed(view, indices, text, file) {
  assert.equal(typeof text, "string", "Missing displayed source " + file);
  const lines = text.split(/[\n\v\f\x1c-\x1e\x85\u2028\u2029]/);
  if (lines.at(-1) === "") lines.pop();
  assert.ok(Array.isArray(indices) && lines.length === indices.length &&
    indices.every((id, i) => Number.isInteger(id) && view.lines[id] === lines[i]),
    "Displayed HLSL differs from " + file);
}

function sharedDisplay(root, view, seen) {
  const files = new Map(), entry = view.name + ".hlsl";
  expand(root, path.join(root, entry), files);
  assert.deepEqual(view.shared.map(s => s.path), [...files.keys()], "Different shared include tree");
  for (const file of view.shared) {
    const text = files.get(file.path);
    displayed(view, file.lines, text, file.path);
    if (file.finalNewline !== undefined) assert.equal(file.finalNewline, text.endsWith("\n"));
    const links = {};
    for (const [, name] of text.matchAll(/^\s*#include\s+"([^"]+)"\s*$/gm)) {
      const target = path.posix.join(path.posix.dirname(file.path), name.replaceAll("\\", "/"));
      links[name] = view.shared.findIndex(s => s.path === target);
      assert.ok(links[name] >= 0, "Missing shared include " + name);
    }
    assert.deepEqual(file.includes, links, "Different shared links for " + file.path);
    seen.add(file.path);
  }
}

async function* snapshots(target, shared, summary) {
  if (fs.statSync(target).isFile()) {
    assert.ok(!shared, "--shared needs a library directory");
    yield json(target);
    return;
  }
  const report = json(path.join(target, "proofs.json"));
  const {format_version, shaders} = report;
  const entries = json(path.join(target, "index.json")).shaders;
  assert.equal(format_version, 1, "Unknown proof format");
  const root = fs.realpathSync(target);
  const selectors = new Map(entries.map(row => [row.selector, row]));
  assert.ok(selectors.size && selectors.size === entries.length, "Empty index or duplicate selector");
  assert.equal(report.summary.variants, shaders.length, "Report count mismatch");
  const reader = path.join(root, "_reader");
  const catalog = payload(path.join(reader, "catalog.js"), "loadShaderCatalog");
  assert.equal(catalog.length, shaders.length, "Catalog size mismatch");
  const sources = new Set(shared ? [shared] : []);
  if (report.shared || report.summary.matched_shared !== undefined) {
    const embedded = path.join(root, "shared");
    assert.equal(fs.realpathSync(embedded), embedded, "Invalid shared source directory");
    sources.add(embedded);
    assert.equal(report.summary.matched_shared, shaders.length, "Incomplete shared source report");
    assert.equal(Object.keys(report.shared).length, shaders.length, "Different shared source count");
    summary.sharedInputs = 0;
  }
  let view, column = 0;
  const seen = new Set();
  summary.checkedDisplay = 0;
  for (const record of shaders) {
    const selector = record.selector;
    const entry = selectors.get(selector);
    assert.ok(/^SM_SHADER_[0-9A-F]{16}$/.test(selector) && entry, "Unexpected shader in report");
    selectors.delete(selector);
    descriptor(entry, record);
    if (entry.dxbc_sha256) assert.equal(entry.dxbc_sha256, record.original_sha256);
    const id = selector.slice(10);
    const data = payload(path.join(reader, "diff", id + ".js"), "loadShaderDiff");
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
        assert.equal(capture.cache_sha256, report.summary[hash], "Cache fingerprint differs from " + id);
      }
    }
    const files = new Map();
    assert.ok(expand(root, path.resolve(root, entry.source), files) === snapshot.input,
      selector + " exported HLSL changed after validation");
    const row = catalog[summary.checkedDisplay];
    for (const [k, v] of Object.entries(entry)) {
      if (!k.endsWith("sha256")) assert.deepEqual(row[k], v, "Changed catalog field " + k);
    }
    assert.equal(row.validation, record.status, "Different displayed result");
    assert.equal(row.layout, record.layout?.kind, "Different program change category");
    assert.deepEqual(row.assumptions, record.assumptions, "Different displayed assumptions");
    assert.equal(row.restored?.status, record.restored?.status, "Different displayed ordered result");
    for (const key of ["fxc", "restored"]) {
      assert.equal(row.packed?.[key], snapshot.packing?.[key]?.record.packed_matches_original,
        "Different displayed packing result");
    }
    const name = entry.source_name;
    if (view?.name !== name) {
      assert.ok(/^\w+$/.test(name), "Invalid module name");
      view = payload(path.join(reader, "module-" + name + ".js"), "loadShaderModule");
      assert.equal(view.name, name, "Wrong module");
      column = 0;
      for (const dir of sources) sharedDisplay(dir, view, seen);
    }
    assert.equal(row.column, column++, "Different module column");
    const paths = [entry.source, entry.bindings, ...entry.libraries], code = view.code[selector];
    assert.equal(code.length, paths.length + 2, "Different displayed file count");
    assert.equal(files.size, paths.length, "Different compiler file count");
    paths.forEach((p, i) => displayed(view, code[i], files.get(p), p));
    const direct = await verifyDisplayedInputs(view, row, snapshot);
    if (report.shared || direct) {
      assert.ok(direct && report.shared?.[selector]?.source_sha256 === row.sharedInput &&
        report.shared[selector].rebuilt_sha256 === record.rebuilt_sha256,
        "Different shared compilation record for " + selector);
      ++summary.sharedInputs;
    }
    ++summary.checkedDisplay;
    yield snapshot;
  }
  assert.equal(selectors.size, 0, "Missing proof records");
  if (sources.size) summary.sharedFiles = seen.size;
}

async function main(args) {
  const {values, positionals} = parseArgs({args, allowPositionals: true, options: {
    "ordered-only": {type: "boolean"}, restored: {type: "boolean"}, corpus: {type: "string"},
    "byte-exact": {type: "boolean"}, "require-all": {type: "boolean"}, shared: {type: "string"},
  }});
  const {restored, corpus, shared} = values, ordered = values["ordered-only"], exact = values["byte-exact"];
  if (positionals.length !== 1 || (values["require-all"] && !corpus)) {
    throw new Error("Usage: node check-library.js [--ordered-only] [--byte-exact | --restored] " +
      "[--corpus DIR [--require-all]] [--shared DIR] <library-directory | replay-bundle.json>");
  }
  if (exact && restored) throw new Error("--byte-exact checks raw FXC and cannot be combined with --restored");
  const summary = {snapshots: 0, exact: 0, program: 0, proved: 0, conditional: 0,
    unresolved: 0, translations: 0, instructions: 0, obligations: 0, open: 0};
  if (restored) Object.assign(summary, {restored: 0, reorderedInstructions: 0, splits: 0});
  const match = corpus ? reference(corpus, summary) : null;
  for await (const data of snapshots(positionals[0], shared && fs.realpathSync(shared), summary)) {
    if (match) match(data);
    ++summary.snapshots;
    try {
      const result = restored ? await checkRestoredSnapshot(data) : await checkShaderSnapshot(data);
      if (exact) {
        // checkShaderSnapshot recomputes both comparisons from the captured binaries.
        if (!result.checkedBytes) throw new Error("--byte-exact found different FXC program bytes");
        if (!data.packing?.fxc) throw new Error("--byte-exact requires a packed FXC capture");
        if (!data.packing.fxc.record.packed_matches_original) {
          throw new Error("--byte-exact found different DXBC after cache packing");
        }
      }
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
      if (result.layout) {
        const {kind} = result.layout.summary;
        const counts = summary.layouts ??= {};
        counts[kind] = (counts[kind] || 0) + 1;
      }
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
  if (values["require-all"]) assert.ok(summary.completeSelection, "Missing shaders from reference corpus");
  console.log(JSON.stringify(summary, null, 2));
  if (summary.unresolved) process.exitCode = 2;
}

main(process.argv.slice(2)).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

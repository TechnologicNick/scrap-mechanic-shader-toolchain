"use strict";

// Keep proof inputs in diffData. The packed view replaces only the container,
// never the shader, the source locations or the formula checked against it.
let packedView = false;
let packedCode;
let orderAvailable = false;

function outputMode(ordered, packed) {
  if (packed) return ordered ? "packed-restored" : "packed";
  return ordered ? "restored" : "fxc";
}

function hasOutput(row, ordered, packed) {
  if (!packed) return !ordered || orderAvailable;
  return typeof row.packed?.[ordered ? "restored" : "fxc"] === "boolean";
}

function activeValidation(row, ordered = restoredView, packed = packedView) {
  const raw = ordered && row.restored ? row.restored.status : row.validation;
  if (!packed || !["dxbc-exact", "program-exact", "proved", "conditional"].includes(raw)) return raw;
  if (row.packed[ordered ? "restored" : "fxc"]) return "dxbc-exact";
  return raw === "dxbc-exact" ? "program-exact" : raw;
}

function cacheEntry() {
  return rawDiff.packing?.[restoredView ? "restored" : "fxc"];
}

function unpackShader(entry, input) {
  if (!entry || entry.binary === undefined) return input;
  const bytes = unpack64(entry.binary);
  const container = checkContainer(bytes);
  const chunks = Object.fromEntries([...container.chunks].map(([key, data]) =>
    [key, [data.byteOffset - bytes.byteOffset, data.byteLength]]));
  return {...input, bytes, chunks, binary: entry.binary};
}

function chunkChanges(before, after) {
  const a = checkContainer(before.bytes), b = checkContainer(after.bytes);
  const names = new Set([...a.chunks.keys(), ...b.chunks.keys()]);
  return [...names].filter(key => {
    const x = a.chunks.get(key), y = b.chunks.get(key);
    return !x || !y || x.length !== y.length || x.some((value, i) => value !== y[i]);
  });
}

function packingDescription(record) {
  if (record.packed_exact) return "Packing preserved every byte.";
  if (record.packed_chunks_exact) return "Container layout changed. Every chunk kept its original contents.";
  return "Packing added empty " + record.packed_added_signatures.join(" and ") + " signatures.";
}

function packingEvidence(add) {
  const entry = cacheEntry();
  if (!entry) return;
  const r = entry.record;
  add("h3", restoredView ? "Packed ordered shader" : "Packed FXC shader");
  add("p", (r.packed_matches_original ? "Every packed byte matches the original. " :
    "The packed bytes differ from the original. ") + packingDescription(r));
  const info = add("details", "");
  info.className = "cacheDetails";
  add("summary", "Cache fingerprints and chunk order", info);
  add("p", "These bytes came from the shader at bundle index " + current.bundle_index +
    ". Export checked the job table and descriptors against the corpus. Replay with the SBC files to check them again.", info);
  add("pre", "Before packing\n" + Object.keys(diffData.rebuilt.chunks).join(" → ") +
    "\nAfter packing\n" + Object.keys(packedCode.chunks).join(" → "), info);
  add("pre", "Packed DXBC · SHA-256\n" + r.packed_dxbc_sha256 +
    "\nRebuilt SBC · SHA-256\n" + entry.cache_sha256, info);
  const links = add("div", "");
  links.className = "packingLinks";
  for (const [mode, title] of [["container", "Compare game to packed ↗"], ["packing", "Compare before and after packing ↗"]]) {
    const button = add("button", title, links);
    button.className = "inspect";
    button.onclick = () => {
      $("evidence").close();
      $("diffMode").value = mode;
      $("chunk").value = "";
      switchBackend(restoredView, true);
    };
  }
}

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseHeadLinks } from "./preload.test.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

const transcript = JSON.parse(fs.readFileSync(path.join(ROOT, "data", "transcript.json"), "utf8"));
const vowels = JSON.parse(fs.readFileSync(path.join(ROOT, "data", "transcript-vowels.json"), "utf8"));
const notes = JSON.parse(fs.readFileSync(path.join(ROOT, "data", "transcript-notes.json"), "utf8"));
const indexHtml = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");

test("data/transcript.json strips id, vf, and t === 'n' entries while keeping core segments", () => {
  assert.equal(transcript.segments.length, 16, "Expected 16 segments");

  let wordCount = 0;
  let idCount = 0;
  let vfCount = 0;
  let noteCount = 0;

  for (const seg of transcript.segments) {
    assert.equal(typeof seg.s, "number");
    assert.equal(typeof seg.e, "number");
    assert.equal(typeof seg.ts, "string");

    for (const item of seg.ar) {
      if (item.t === "n") noteCount++;
      if ("id" in item) idCount++;
      if ("vf" in item) vfCount++;
      if (item.t !== "n" && item.t !== "p") {
        wordCount++;
        assert.equal(typeof item.v, "string");
        assert.equal(typeof item.s, "number");
        assert.equal(typeof item.e, "number");
      }
    }

    for (const field of ["ms", "en"]) {
      for (const item of seg[field]) {
        if (item.t === "n") noteCount++;
        if ("id" in item) idCount++;
        if ("vf" in item) vfCount++;
      }
    }
  }

  assert.equal(wordCount, 795, "Expected 795 core Arabic words");
  assert.equal(idCount, 0, "Expected zero id fields in core transcript.json");
  assert.equal(vfCount, 0, "Expected zero vf fields in core transcript.json");
  assert.equal(noteCount, 0, "Expected zero t === 'n' visual notes in core transcript.json");
});

test("data/transcript-vowels.json has 795 full-vowel strings aligned with word count", () => {
  assert.ok(Array.isArray(vowels), "Expected vowels payload to be an array");
  assert.equal(vowels.length, 795, "Expected 795 full-vowel entries");
  for (let i = 0; i < vowels.length; i++) {
    assert.equal(typeof vowels[i], "string", `Expected string at vowel index ${i}`);
    assert.ok(vowels[i].length > 0, `Expected non-empty vowel string at index ${i}`);
  }
});

test("data/transcript-notes.json has 260 visual notes with valid insertion offsets", () => {
  assert.ok(Array.isArray(notes), "Expected notes payload to be an array");
  assert.equal(notes.length, transcript.segments.length, "Expected one notes bucket per segment");

  let totalNotes = 0;
  for (let segIdx = 0; segIdx < notes.length; segIdx++) {
    const seg = transcript.segments[segIdx];
    const bucket = notes[segIdx];
    for (const field of ["ar", "ms", "en"]) {
      assert.ok(Array.isArray(bucket[field]), `Expected array for segment ${segIdx}.${field}`);
      const maxOffset = seg[field].length;
      for (const entry of bucket[field]) {
        assert.equal(typeof entry.i, "number");
        assert.ok(
          Number.isInteger(entry.i) && entry.i >= 0 && entry.i <= maxOffset,
          `Invalid offset ${entry.i} for segment ${segIdx}.${field} (max ${maxOffset})`
        );
        assert.equal(typeof entry.v, "string");
        assert.ok(entry.v.length > 0);
        totalNotes++;
      }
    }
  }

  assert.equal(totalNotes, 260, "Expected 260 total visual notes");
});

test("index.html does not preload optional vowels or notes JSON assets", () => {
  const links = parseHeadLinks(indexHtml);
  const preloadedHrefs = links
    .filter((attrs) => (attrs.rel || "").toLowerCase().split(/\s+/).includes("preload"))
    .map((attrs) => attrs.href);

  assert.ok(preloadedHrefs.includes("data/transcript.json"));
  assert.ok(!preloadedHrefs.includes("data/transcript-vowels.json"));
  assert.ok(!preloadedHrefs.includes("data/transcript-notes.json"));
});

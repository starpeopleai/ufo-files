const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const run = query => vm.runInNewContext(fs.readFileSync("search.js", "utf8").replace(/init\(\);\s*$/, "") + query, {TextEncoder});
test("straight and smart quotes select complete phrases", () => {
  assert.equal(run('parseQuery(\'radar “cosmic dream” "night sky"\').phrases.join("|")'), "cosmic dream|night sky");
  assert.equal(run('parseQuery(\'radar “cosmic dream”\').keywords.join("|")'), "radar");
  assert.deepEqual(Array.from(run(`keywords=[]; phrases=[phraseRegex("cosmic dream")]; const t="dream cosmic; cosmic vivid dream; Cosmic\\nDream; cosmic dreams; microcosmic dream; cosmic dream."; passageHits(t).map(([a,b])=>t.slice(a,b))`)), ["Cosmic\nDream","cosmic dream"]);
  assert.equal(run('phraseRegex("A+B").test("AAB")'), false);
});
test("full-width adjacent term keys distinguish common corpus collisions", () => {
  assert.equal(run('pairCode("cosmic","dream",22)'), run('pairCode("where","he",22)'));
  assert.notEqual(run('pairCode("cosmic","dream",32)'), run('pairCode("where","he",32)'));
});

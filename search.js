"use strict";

const INDEX = "https://raw.githubusercontent.com/starpeopleai/ufo-files/";
const SOURCE = "https://raw.githubusercontent.com/starpeopleai/machine-data/";
const find = selector => document.querySelector(selector);
const words = text => text.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").match(/[\p{L}\p{N}]+/gu) || [];
let manifest, directory, matchedIds, pageOffset, keywords, phrases, selection = 0, sourceController;

function parseQuery(query) {
  const phrases = [];
  const rest = query.replace(/"([^"]+)"|“([^”]+)”/gu, (_, straight, smart) => {
    const phrase = (straight || smart).trim();
    if (words(phrase).length) phrases.push(phrase);
    return " ";
  });
  return { phrases, keywords: [...new Set(words(rest))] };
}

function phraseRegex(phrase) {
  const literal = phrase.split(/\s+/u).map(part => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
  const word = "[\\p{L}\\p{N}\\p{M}]";
  const start = /^[\p{L}\p{N}\p{M}]/u.test(phrase) ? `(?<!${word})` : "";
  const end = /[\p{L}\p{N}\p{M}]$/u.test(phrase) ? `(?!${word})` : "";
  return new RegExp(start + literal + end, "giu");
}

function passageHits(text) {
  const hits = [];
  for (const pattern of phrases) {
    for (const match of text.matchAll(pattern)) hits.push([match.index, match.index + match[0].length]);
  }
  const wanted = new Set(keywords);
  if (wanted.size) for (const m of text.matchAll(/[\p{L}\p{N}\p{M}]+/gu)) {
    if (words(m[0]).some(word => wanted.has(word))) hits.push([m.index, m.index + m[0].length]);
  }
  hits.sort((a,b) => a[0] - b[0] || b[1] - a[1]);
  const merged = [];
  for (const hit of hits) {
    const last = merged.at(-1);
    if (last && last[1] > hit[0]) last[1] = Math.max(last[1], hit[1]);
    else merged.push(hit);
  }
  return merged;
}

function pairCode(left, right, bits) {
  let crc = -1;
  for (const byte of new TextEncoder().encode(left + " " + right)) {
    crc ^= byte;
    for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  if (bits === 32) return (~crc) >>> 0;
  return (~crc) & ((1 << bits) - 1);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw Error(`Request failed (${response.status})`);
  return response;
}

const cache = new Map();
async function shard(name) {
  if (!cache.has(name)) {
    const promise = request(directory + name + ".gz").then(async response => {
      const stream = response.body.pipeThrough(new DecompressionStream("gzip"));
      return new Response(stream).json();
    });
    if (cache.size >= 64) cache.delete(cache.keys().next().value);
    cache.set(name, promise);
  }
  try { return await cache.get(name); }
  catch (error) { cache.delete(name); throw error; }
}

async function postings(term) {
  const hash = new DataView(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(term)));
  const dict = await shard("terms-" + hash.getUint16(0) % manifest.buckets);
  return decodePostings(dict, term);
}

function decodePostings(dict, term) {
  if (!Object.hasOwn(dict, term)) return [];
  const bytes = atob(dict[term]);
  const ids = [];
  let id = 0, delta = 0, factor = 1;
  for (let i = 0; i < bytes.length; i++) {
    const byte = bytes.charCodeAt(i);
    delta += (byte & 127) * factor;
    if (byte & 128) factor *= 128;
    else { id += delta; ids.push(id); delta = 0; factor = 1; }
  }
  return ids;
}

function intersect(left, right) {
  const result = [];
  let i = 0, j = 0;
  while (i < left.length && j < right.length) {
    if (left[i] < right[j]) i++;
    else if (right[j] < left[i]) j++;
    else { result.push(left[i]); i++; j++; }
  }
  return result;
}

function recordBody(raw, kind) {
  if (kind === "transcript") {
    const times = [];
    let length = 0;
    const lines = [];
    for (const row of raw.split(/\r?\n/)) {
      const fields = /^(\d+)\t[^\t]+\t(.*)$/.exec(row);
      if (!fields) continue;
      times.push({ offset: length, ms: Number(fields[1]) });
      lines.push(fields[2]);
      length += fields[2].length + 1;
    }
    return { text: lines.join("\n"), times };
  }
  let text = kind === "paired" ? raw : raw.slice(raw.indexOf("\n") + 1);
  if (kind === "ocr") text = text.replace(/^\{"alpha_words".*(?:\n|$)/gm, "");
  return { text, times: [] };
}

function timestamp(ms) {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map((n, i) => i ? String(n).padStart(2, "0") : n).join(":");
}

function sourceUrl(doc) {
  const base = doc[4] === "lfs" ? "https://media.githubusercontent.com/media/starpeopleai/machine-data/" : SOURCE;
  return base + manifest.revision + "/" + doc[0].split("/").map(encodeURIComponent).join("/");
}

async function showRecord(doc, button, verified) {
  const ticket = ++selection;
  sourceController?.abort();
  sourceController = new AbortController();
  document.querySelector(".result[aria-current]")?.removeAttribute("aria-current");
  button.setAttribute("aria-current", "true");
  const [path, title, kind, lang] = doc;
  const detail = find("#detail");
  detail.replaceChildren(element("small", [path.split("/")[0], lang].filter(Boolean).join(" · ")), element("h2", title));
  const url = sourceUrl(doc);
  const pane = detail.closest(".record");
  pane.scrollTop = 0;
  const source = element("a", "Open original record ↗");
  source.href = url; source.target = "_blank"; source.rel = "noopener";
  const status = element("p", "Loading passage…");
  detail.append(source, status);
  try {
    const {text, times} = verified || recordBody(await (await request(url, {signal: sourceController.signal})).text(), kind);
    if (ticket !== selection) return;
    const hits = passageHits(text);
    if (!hits.length) { status.textContent = "No matching passage could be located in this record."; return; }
    status.remove();
    const nav = element("div", undefined, "match-nav");
    const counter = element("span");
    counter.setAttribute("aria-live", "polite");
    const prev = element("button", "Previous", "button"), next = element("button", "Next", "button");
    const passage = element("p", undefined, "passage");
    const expand = element("button", "Show more context", "button");
    nav.append(counter, prev, next); detail.append(nav, passage, expand);
    let active = 0, radius = 400;
    function render() {
      const [start, end] = hits[active];
      let from = Math.max(0, start - radius);
      if (radius === 400) {
        // Caption records can have many short timestamp lines before the match.
        const lead = text.slice(from, start).split("\n").slice(-3).join("\n");
        from = start - lead.length;
      }
      const to = Math.min(text.length, end + radius);
      let index = active;
      while (index && hits[index-1][1] > from) index--;
      let pos = from;
      passage.replaceChildren(document.createTextNode(from ? "… " : ""));
      while (index < hits.length && hits[index][0] < to) {
        const [a, b] = hits[index];
        passage.append(text.slice(pos, Math.max(pos, a)), element("mark", text.slice(Math.max(a, from), Math.min(b, to)), index === active ? "current" : ""));
        pos = b; index++;
      }
      passage.append(text.slice(pos, to), to < text.length ? " …" : "");
      const time = times.length ? times.findLast(t => t.offset <= start) : null;
      counter.textContent = `Match ${active+1} of ${hits.length}${time ? " · " + timestamp(time.ms) : ""}`;
      expand.hidden = !from && to === text.length;
      prev.disabled = active === 0; next.disabled = active + 1 === hits.length;
      const mark = passage.querySelector("mark.current").getBoundingClientRect();
      const bounds = pane.getBoundingClientRect();
      if (mark.top < bounds.top || mark.bottom > bounds.bottom) {
        pane.scrollTop += mark.top - bounds.top - bounds.height / 2;
      }
    }
    expand.onclick = () => { radius *= 2; render(); };
    prev.onclick = () => { active--; radius = 400; render(); }; next.onclick = () => { active++; radius = 400; render(); };
    render();
  } catch (error) {
    if (ticket !== selection) return;
    status.textContent = "Couldn’t load this passage. ";
    const retry = element("button", "Retry", "button");
    retry.onclick = () => showRecord(doc, button); status.append(retry);
  }
}

async function moreResults() {
  const more = find("#more");
  more.disabled = true;
  try {
    let added = 0;
    while (pageOffset < matchedIds.length && added < 30) {
      const ids = matchedIds.slice(pageOffset, pageOffset + Math.min(phrases.length ? 8 : 30, 30 - added));
      const rows = await Promise.all(ids.map(async id => {
        const doc = (await shard("docs-" + Math.floor(id / manifest.chunk)))[id % manifest.chunk];
        if (!phrases.length) return {doc};
        const raw = await (await request(sourceUrl(doc))).text();
        const body = recordBody(raw, doc[2]);
        if (phrases.every(pattern => body.text.search(pattern) >= 0)) return {doc, body};
      }));
      for (const row of rows.filter(Boolean)) {
        const {doc} = row;
        const [path, title, , language] = doc;
        const button = element("button", undefined, "result");
        button.append(element("span", title), element("small", [path.split("/")[0], language].filter(Boolean).join(" · ")));
        button.onclick = () => showRecord(doc, button);
        find("#list").append(button);
        if (!selection) showRecord(doc, button, row.body);
        added++;
      }
      pageOffset += ids.length;
    }
    more.hidden = pageOffset >= matchedIds.length;
    more.textContent = "More results";
    const count = phrases.length ? find("#list").childElementCount : matchedIds.length;
    find("#status").textContent = `${count.toLocaleString()} matching document${count === 1 ? "" : "s"}${phrases.length && !more.hidden ? " so far" : ""}`;
  } catch {
    find("#status").textContent = "Couldn’t load the result list.";
    more.textContent = "Retry results"; more.hidden = false;
  } finally { more.disabled = false; }
}

async function init() {
  const query = new URLSearchParams(location.search).get("q") || "";
  find("#query").value = query;
  const parsed = parseQuery(query);
  keywords = parsed.keywords;
  phrases = parsed.phrases.map(phraseRegex);
  const terms = [...new Set([...keywords, ...parsed.phrases.flatMap(words)])];
  const status = find("#status");
  if (terms.length) status.textContent = "Searching the archive…";
  try {
    const pointer = await (await request(INDEX + "corpus-search-index/current.json", {cache:"no-cache"})).json();
    if (!/^[a-f0-9]{40}$/.test(pointer.commit)) throw Error("Invalid search index");
    directory = INDEX + pointer.commit + "/";
    manifest = await (await request(directory + "manifest.json")).json();
    if (manifest.schema !== 1 || !/^[a-f0-9]{40}$/.test(manifest.revision)) throw Error("Invalid search manifest");
    find("#coverage").textContent = manifest.documents.toLocaleString() + " searchable records";
    if (!terms.length) { if (query) status.textContent = "Enter a word or number to search."; return; }
    const lookups = terms.map(postings);
    if (manifest.pairBits) {
      const codes = new Set();
      for (const phrase of parsed.phrases) {
        const tokens = words(phrase);
        for (let i = 1; i < tokens.length; i++) codes.add(pairCode(tokens[i-1], tokens[i], manifest.pairBits));
      }
      for (const code of codes) lookups.push(shard("pairs-" + code % manifest.buckets).then(dict => decodePostings(dict, code)));
    }
    const sets = (await Promise.all(lookups)).sort((a,b) => a.length - b.length);
    matchedIds = sets.reduce(intersect); pageOffset = 0;
    find("#more").onclick = moreResults;
    await moreResults();
  } catch {
    status.textContent = "Couldn’t reach the archive index. ";
    const retry = element("button", "Retry", "button"); retry.onclick = () => location.reload(); status.append(retry);
  }
}
init();

import { project, worldWidth, worldHeight } from "./equal-earth.mjs";

const ns = "http://www.w3.org/2000/svg";
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const maxZoom = 24;
const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
function svg(tag, attrs = {}, content = "") {
  const node = document.createElementNS(ns, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (content) node.textContent = content;
  return node;
}

export async function loadLand() {
  const [world, states] = await Promise.all(["./crash-world.svg", "./crash-us-states.json"].map(async file => {
    const response = await fetch(new URL(file, import.meta.url));
    if (!response.ok) throw new Error(`Crash Site basemap unavailable (${response.status})`);
    return response;
  }));
  const [svgText, us] = await Promise.all([world.text(), states.json()]);
  const doc = new DOMParser().parseFromString(svgText, "image/svg+xml");
  const countries = [...doc.querySelectorAll("path")].map(node => node.getAttribute("d"));
  if (!countries.length) throw new Error("Crash Site basemap contains no country outlines");
  return {countries, us};
}

function graticule() {
  const curves = [];
  function line(points) {
    curves.push("M" + points.map(({x, y}) => x.toFixed(2) + "," + y.toFixed(2)).join(" "));
  }
  for (let lon = -180; lon <= 180; lon += 30) {
    line(Array.from({length: 91}, (_, i) => project(lon, i * 2 - 90)));
  }
  for (let lat = -90; lat <= 90; lat += 30) line([project(-180, lat), project(180, lat)]);
  return curves.join("");
}

function placeLabel(point, textWidth, labels, pins, width, height) {
  // Prefer a short leader. Try the other side and adjacent rows for nearby sites.
  for (const dy of [-9, 14, -27, 32, -45, 50, -63, 68]) {
    for (const side of [1, -1]) {
      const x = point.x + (side === 1 ? 9 : -9 - textWidth);
      const y = point.y + dy;
      const box = { left: x - 3, top: y - 12, right: x + textWidth + 3, bottom: y + 4 };
      if (box.left < 1 || box.top < 1 || box.right > width || box.bottom > height) continue;
      if (labels.some(b => overlaps(b, box))) continue;
      if (pins.some(p => p.x + 3 > box.left && p.x - 3 < box.right && p.y + 3 > box.top && p.y - 3 < box.bottom)) continue;
      labels.push(box);
      return { x, y, endX: side === 1 ? x - 2 : x + textWidth + 2 };
    }
  }
  return null;
}

export class CrashSiteMap {
  constructor(chart, basemap, sites, inspect, saveCamera, saved) {
    this.chart = chart;
    this.sites = sites.map(site => ({site, point: project(site.longitude, site.latitude)}));
    this.inspect = inspect;
    this.saveCamera = saveCamera;
    this.camera = saved && [saved.k, saved.x, saved.y].every(Number.isFinite)
      ? {k: clamp(saved.k, 1, maxZoom), x: saved.x, y: saved.y} : {k: 1, x: 0, y: 0};
    this.pointers = new Map();
    this.layer = svg("g", {class: "crash-cartography", "aria-hidden": "true"});
    const countries = svg("g", {class: "crash-countries", "fill-rule": "evenodd"});
    for (const d of basemap.countries) countries.append(svg("path", {d}));
    this.layer.append(countries, svg("path", {d: graticule(), class: "crash-grid"}),
      svg("path", {d: basemap.us.border, class: "crash-state-borders", "vector-effect": "non-scaling-stroke"}));
    this.states = basemap.us.labels;
    this.stateLabels = svg("g", {class: "crash-state-labels", "aria-hidden": "true"});
    this.marks = svg("g", {class: "crash-sites"});
    this.surface = svg("svg", {width: "100%", height: "100%", tabindex: 0, role: "group",
      "aria-label": "Crash Site world map. Use plus and minus to zoom, arrow keys to pan, and Home to fit the world."});
    this.surface.append(svg("rect", {width: "100%", height: "100%", fill: "#f4f3ec", "aria-hidden": "true"}), this.layer, this.stateLabels, this.marks);
    chart.replaceChildren(this.surface);
    this.bindGestures();
  }

  layout(width, height, region, selected) {
    this.width = width;
    this.height = height;
    this.fit = Math.min(width / worldWidth, height / worldHeight);
    this.region = region;
    this.selected = selected;
    this.chart.setAttribute("viewBox", `0 0 ${width} ${height}`);
    this.draw();
  }

  draw() {
    const {width, height, camera} = this;
    const scale = camera.k * this.fit;
    const maxX = Math.max(0, (worldWidth - width / scale) / 2);
    const maxY = Math.max(0, (worldHeight - height / scale) / 2);
    camera.x = clamp(camera.x, -maxX, maxX);
    camera.y = clamp(camera.y, -maxY, maxY);
    const tx = width / 2 - camera.x * scale, ty = height / 2 - camera.y * scale;
    this.layer.setAttribute("transform", `translate(${tx} ${ty}) scale(${scale})`);
    // Keep coastlines and borders legible at every zoom, including in vector PDF export.
    this.layer.setAttribute("stroke-width", Math.min(.72, .35 + camera.k * .07) / scale);
    const pins = this.sites.filter(({site}) => this.region === "all" || site.region === this.region)
      .map(({site, point}) => ({site, x: point.x * scale + tx, y: point.y * scale + ty}))
      .filter(p => p.x >= 0 && p.y >= 0 && p.x <= width && p.y <= height);
    // Coalesce dots that would overlap at this scale. Zooming separates the localities.
    const groups = [];
    for (const pin of pins) {
      const group = camera.k === maxZoom ? null : groups.find(g => g.every(other => Math.hypot(other.x - pin.x, other.y - pin.y) < 20));
      if (group) group.push(pin); else groups.push([pin]);
    }
    this.clusters = new Map();
    const labels = [];
    const focused = document.activeElement?.closest("[data-crash-site]")?.dataset.crashSite;
    const fragment = document.createDocumentFragment();
    for (const members of groups) {
      const pin = members[0];
      if (members.length > 1) {
        const x = members.reduce((sum, item) => sum + item.x, 0) / members.length;
        const y = members.reduce((sum, item) => sum + item.y, 0) / members.length;
        const id = "cluster-" + pin.site.id;
        this.clusters.set(id, {x, y});
        const names = members.map(item => item.site.name).join(", ");
        const group = svg("g", {class: "crash-pin crash-cluster", "data-crash-site": id, tabindex: 0, role: "button",
          "aria-label": `Zoom to ${members.length} sites: ${names}`});
        group.append(svg("title", {}, `${names} · select to zoom`), svg("circle", {cx:x, cy:y, r:10, class:"crash-dot"}),
          svg("text", {x, y:y + 3.5, class:"crash-cluster-count"}, String(members.length)));
        fragment.append(group);
        continue;
      }
      const {site, x, y} = pin;
      const group = svg("g", {class: "crash-pin", "data-crash-site": site.id, tabindex: 0, role: "button",
        "aria-label": `${site.name}, ${site.date}. Inspect report.`});
      group.append(svg("title", {}, `${site.name} · ${site.date} · ${site.locality}`));
      const label = placeLabel(pin, site.name.length * 7.3, labels, pins, width, height);
      if (label) {
        group.append(svg("line", {x1: x, y1: y, x2: label.endX, y2: label.y - 4, class: "crash-leader"}));
        group.append(svg("rect", {x: label.x - 2, y: label.y - 13, width: site.name.length * 7.3 + 4, height: 18, fill: "transparent"}));
        group.append(svg("text", {x: label.x, y: label.y, class: "crash-label"}, site.name));
      }
      group.append(svg("circle", {cx: x, cy: y, r: 9, fill: "transparent"}));
      group.append(svg("circle", {cx: x, cy: y, r: this.selected === site.id ? 5.5 : 4, class: site.precision === "region" ? "crash-region-dot" : "crash-dot"}));
      fragment.append(group);
    }
    this.marks.replaceChildren(fragment);
    const stateLabels = document.createDocumentFragment();
    if (scale >= 2) {
      // Lay state labels in screen coordinates after reserving room for site names and clusters.
      const boxAround = ({x,y}, r) => ({left:x-r, right:x+r, top:y-r, bottom:y+r});
      const occupied = [...labels, ...pins.map(p => boxAround(p, 6)), ...Array.from(this.clusters.values(), p => boxAround(p, 11))];
      for (const state of this.states) {
        const x = state.x * scale + tx, y = state.y * scale + ty;
        const box = {left:x-9, right:x+9, top:y-7, bottom:y+7};
        if (box.left < 0 || box.right > width || box.top < 0 || box.bottom > height) continue;
        if (occupied.some(b => overlaps(b, box))) continue;
        occupied.push(box);
        const label = svg("text", {x, y:y+3, class:"crash-state-label"}, state.code);
        label.append(svg("title", {}, state.name));
        stateLabels.append(label);
      }
    }
    this.stateLabels.replaceChildren(stateLabels);
    if (focused) this.marks.querySelector(`[data-crash-site="${CSS.escape(focused)}"]`)?.focus({preventScroll:true});
    document.querySelector("#crashZoomOut").disabled = camera.k <= 1;
    document.querySelector("#crashZoomIn").disabled = camera.k >= maxZoom;
    document.querySelector("#crashZoomLevel").textContent = `${Number(camera.k.toFixed(1))}×`;
  }

  move(k, from, to = from) {
    const oldScale = this.camera.k * this.fit;
    this.camera.k = clamp(k, 1, maxZoom);
    const newScale = this.camera.k * this.fit;
    this.camera.x += (from.x - this.width / 2) / oldScale - (to.x - this.width / 2) / newScale;
    this.camera.y += (from.y - this.height / 2) / oldScale - (to.y - this.height / 2) / newScale;
    if (!this.frame) this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      if (this.surface.isConnected) this.draw();
    });
  }

  remember() {
    this.draw();
    const {k, x, y} = this.camera;
    this.saveCamera(k === 1 ? null : {k: +k.toFixed(4), x: +x.toFixed(4), y: +y.toFixed(4)});
  }

  zoom(factor) {
    this.move(this.camera.k * factor, {x: this.width / 2, y: this.height / 2});
    this.remember();
  }

  reset() {
    this.camera = {k: 1, x: 0, y: 0};
    this.remember();
  }

  bindGestures() {
    const surface = this.surface;
    const local = e => {
      const r = this.chart.getBoundingClientRect();
      return {x: e.clientX - r.left, y: e.clientY - r.top};
    };
    const open = id => {
      const cluster = this.clusters.get(id);
      if (cluster) {
        this.move(this.camera.k * 2.7, cluster, {x: this.width / 2, y: this.height / 2});
        this.remember();
        return;
      }
      const record = this.sites.find(({site}) => site.id === id);
      if (record) this.inspect(record.site);
    };
    const touchSpan = () => {
      const [a, b] = this.pointers.values();
      return b ? {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y))} : {...a, span: 1};
    };
    surface.addEventListener("wheel", event => {
      event.preventDefault();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? this.height : 1;
      this.move(this.camera.k * Math.exp(-clamp(event.deltaY * unit, -300, 300) * .003), local(event));
      clearTimeout(this.wheelTimer);
      this.wheelTimer = setTimeout(() => { if (surface.isConnected) this.remember(); }, 150);
    }, {passive: false});
    surface.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      const p = local(event);
      this.pointers.set(event.pointerId, p);
      this.tap = this.pointers.size === 1 ? {id: event.target.closest("[data-crash-site]")?.dataset.crashSite, ...p} : null;
      surface.setPointerCapture(event.pointerId);
    });
    surface.addEventListener("pointermove", event => {
      if (!this.pointers.has(event.pointerId)) return;
      const before = touchSpan(), p = local(event);
      this.pointers.set(event.pointerId, p);
      const after = touchSpan();
      if (this.tap && Math.hypot(this.tap.x - p.x, this.tap.y - p.y) <= 3) return;
      this.tap = null;
      this.move(this.camera.k * after.span / before.span, before, after);
    });
    const finish = event => {
      if (!this.pointers.delete(event.pointerId)) return;
      if (!this.pointers.size) {
        if (event.type === "pointerup" && this.tap?.id) open(this.tap.id);
        else this.remember();
      }
      this.tap = null;
    };
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) surface.addEventListener(type, finish);
    surface.addEventListener("click", event => {
      if (event.detail === 0) open(event.target.closest("[data-crash-site]")?.dataset.crashSite);
    });
    surface.addEventListener("keydown", event => {
      const id = event.target.closest("[data-crash-site]")?.dataset.crashSite;
      const center = {x: this.width / 2, y: this.height / 2};
      const arrows = {ArrowLeft: [64, 0], ArrowRight: [-64, 0], ArrowUp: [0, 64], ArrowDown: [0, -64]};
      if (id && ["Enter", " "].includes(event.key)) open(id);
      else if (event.key === "+" || event.key === "=") this.zoom(1.5);
      else if (event.key === "-") this.zoom(1 / 1.5);
      else if (event.key === "Home") this.reset();
      else if (arrows[event.key]) {
        const [dx, dy] = arrows[event.key];
        this.move(this.camera.k, center, {x: center.x + dx, y: center.y + dy});
        this.remember();
      } else return;
      event.preventDefault();
    });
  }
}

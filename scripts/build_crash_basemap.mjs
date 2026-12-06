// Input: Natural Earth v5.1.2, ne_10m_admin_0_countries_lakes.geojson (public domain).
// node scripts/build_crash_basemap.mjs countries-lakes.geojson assets/map/crash-world.svg [admin1-lines.geojson admin1-regions.geojson assets/map/crash-us-states.json]
import { readFileSync, writeFileSync } from "node:fs";
import { project, worldWidth, worldHeight } from "../assets/map/equal-earth.mjs";

const [input, output, linesFile, regionsFile, statesOutput] = process.argv.slice(2);
if (![2, 5].includes(process.argv.length - 2)) throw new Error("Expected country input and output, optionally followed by both state inputs and their output");
const features = JSON.parse(readFileSync(input, "utf8")).features;
// Subpixel at a 1920px viewport and 24× zoom. Retain each island and interior ring.
const tolerance = 0.016;
function simplify(points, start, end, keep) {
  const a = points[start], b = points[end];
  const dx = b.x - a.x, dy = b.y - a.y, length = dx * dx + dy * dy;
  let furthest = -1, distance = tolerance * tolerance;
  for (let i = start + 1; i < end; i++) {
    const p = points[i];
    const t = length ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length)) : 0;
    const error = (p.x - a.x - t * dx) ** 2 + (p.y - a.y - t * dy) ** 2;
    if (error > distance) { distance = error; furthest = i; }
  }
  if (furthest < 0) return;
  simplify(points, start, furthest, keep);
  keep.push(points[furthest]);
  simplify(points, furthest, end, keep);
}
function projectedPath(ring, closed) {
  const points = [];
  for (let i = 0; i < ring.length; i++) {
    const [lon, lat] = ring[i];
    if (i) {
      const [x, y] = ring[i - 1];
      if (Math.abs(lon - x) > 180) throw new Error("Expected antimeridian-cut Natural Earth geometry");
      const segments = Math.ceil(Math.max(Math.abs(lon - x), Math.abs(lat - y)) / 1.5);
      for (let j = 1; j < segments; j++) points.push(project(x + (lon - x) * j / segments, y + (lat - y) * j / segments));
    }
    points.push(project(lon, lat));
  }
  const keep = [points[0]];
  simplify(points, 0, points.length - 1, keep);
  if (!closed) keep.push(points.at(-1));
  const vertices = closed && keep.length < 3 ? points.slice(0, -1) : keep;
  return "M" + vertices.map(p => Number(p.x.toFixed(3)) + "," + Number(p.y.toFixed(3))).join(" ") + (closed ? "Z" : "");
}
const paths = features.map(({geometry}) => {
  const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
  return '<path d="' + polygons.flat().map(ring => projectedPath(ring, true)).join("") + '"/>';
});
writeFileSync(output, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-500 ${-worldHeight / 2} ${worldWidth} ${worldHeight}">
<metadata>Natural Earth 1:10m Admin 0 Countries without boundary lakes, v5.1.2. Public domain. Equal Earth projection. Source: https://github.com/nvkelso/natural-earth-vector/blob/v5.1.2/geojson/ne_10m_admin_0_countries_lakes.geojson</metadata>
${paths.join("\n")}
</svg>\n`);

if (statesOutput) {
  const lines = JSON.parse(readFileSync(linesFile, "utf8")).features;
  const regions = JSON.parse(readFileSync(regionsFile, "utf8")).features;
  const border = lines.filter(({properties}) => properties.ADM0_A3 === "USA").flatMap(({geometry}) =>
    geometry.type === "MultiLineString" ? geometry.coordinates : [geometry.coordinates]
  ).map(line => projectedPath(line, false)).join("");
  const labels = regions.map(({properties}) => properties)
    .filter(p => p.adm0_a3 === "USA" && (p.type_en === "State" || p.postal === "DC"))
    .map(p => ({code: p.postal, name: p.name, ...project(p.longitude, p.latitude)}))
    .sort((a, b) => a.code.localeCompare(b.code));
  if (!border || new Set(labels.map(label => label.code)).size !== 51) throw new Error("Expected US boundaries, 50 states and DC");
  writeFileSync(statesOutput, JSON.stringify({border, labels}) + "\n");
}

// Input: Natural Earth v5.1.2, ne_10m_admin_0_countries_lakes.geojson (public domain).
// node scripts/build_crash_basemap.mjs input.geojson assets/map/crash-world.svg
import { readFileSync, writeFileSync } from "node:fs";
import { project, worldWidth, worldHeight } from "../assets/map/equal-earth.mjs";

const [input, output] = process.argv.slice(2);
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
function ringPath(ring) {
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
  const vertices = keep.length >= 3 ? keep : points.slice(0, -1);
  return "M" + vertices.map(p => Number(p.x.toFixed(3)) + "," + Number(p.y.toFixed(3))).join(" ") + "Z";
}
const paths = features.map(({geometry}) => {
  const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
  return '<path d="' + polygons.flat().map(ringPath).join("") + '"/>';
});
writeFileSync(output, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-500 ${-worldHeight / 2} ${worldWidth} ${worldHeight}">
<metadata>Natural Earth 1:10m Admin 0 Countries without boundary lakes, v5.1.2. Public domain. Equal Earth projection. Source: https://github.com/nvkelso/natural-earth-vector/blob/v5.1.2/geojson/ne_10m_admin_0_countries_lakes.geojson</metadata>
${paths.join("\n")}
</svg>\n`);

// Optional relief: unzip SR_HR.tif from https://naturalearth.s3.amazonaws.com/10m_raster/SR_HR.zip
// and append the TIFF and destination PNG to the command above (requires ImageMagick).
if (process.argv[4] && process.argv[5]) {
  const {execFileSync} = await import("node:child_process");
  const width = 6400, height = Math.round(width * worldHeight / worldWidth);
  const sourceW = 10800, sourceH = 5400;
  const pixels = execFileSync("magick", [process.argv[4], "-resize", `${sourceW}x${sourceH}!`, "-depth", "8", "gray:-"], {maxBuffer: 80e6});
  const rgba = Buffer.alloc(width * height * 4);
  for (let y = 0; y < height; y++) {
    const targetY = ((y + .5) / height - .5) * worldHeight;
    let lo = -90, hi = 90;
    for (let i = 0; i < 24; i++) {
      const mid = (lo + hi) / 2;
      if (project(0, mid).y > targetY) lo = mid; else hi = mid;
    }
    const lat = (lo + hi) / 2;
    const extent = project(180, lat).x;
    const sourceY = Math.max(0, Math.min(sourceH - 1, (90 - lat) / 180 * sourceH - .5));
    const iy = Math.floor(sourceY), fy = sourceY - iy;
    for (let x = 0; x < width; x++) {
      const wx = ((x + .5) / width - .5) * worldWidth;
      if (Math.abs(wx) > extent) continue;
      const sx = Math.max(0, Math.min(sourceW - 1, ((wx / extent + 1) / 2) * sourceW - .5));
      const ix = Math.floor(sx), jx = Math.min(sourceW - 1, ix + 1), fx = sx - ix;
      const sample = row => pixels[row * sourceW + ix] * (1 - fx) + pixels[row * sourceW + jx] * fx;
      const shade = sample(iy) * (1 - fy) + sample(Math.min(sourceH - 1, iy + 1)) * fy - 206;
      const offset = 4 * (y * width + x);
      // The source's flat ocean tint is 206. Only elevation shading carries opacity.
      const ink = shade < 0 ? 0 : 255;
      rgba[offset] = rgba[offset + 1] = rgba[offset + 2] = ink;
      rgba[offset + 3] = Math.min(200, 4 * Math.round(Math.abs(shade) * (shade < 0 ? .35 : .95)));
    }
  }
  execFileSync("magick", ["-size", `${width}x${height}`, "-depth", "8", "rgba:-", "-strip", "-alpha", "on", "-define", "png:color-type=4", process.argv[5]], {input: rgba});
}

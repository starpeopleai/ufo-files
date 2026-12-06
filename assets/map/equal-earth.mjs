// Spherical Equal Earth forward projection (Šavrič, Patterson and Jenny).
// The world is 1000 drawing units wide, centered on the Greenwich meridian.
const A1 = 1.340264, A2 = -0.081106, A3 = 0.000893, A4 = 0.003796;
const M = Math.sqrt(3) / 2;
const units = 500 * M * A1 / Math.PI;

export function project(longitude, latitude) {
  const theta = Math.asin(M * Math.sin(latitude * Math.PI / 180));
  const t2 = theta * theta;
  const t6 = t2 * t2 * t2;
  const slope = A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2);
  return {
    x: units * longitude * Math.PI / 180 * Math.cos(theta) / (M * slope),
    y: -units * theta * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
  };
}

export const worldWidth = 1000;
export const worldHeight = 2 * project(0, -90).y;

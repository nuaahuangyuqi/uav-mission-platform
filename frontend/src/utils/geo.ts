import type { Origin, Point } from '../types';

const a = 6378137;
const e2 = 6.6943799901413165e-3;
const rad = Math.PI / 180;

function basis(origin: Origin) {
  const lat = origin.lat * rad;
  const lon = origin.lon * rad;
  const s = Math.sin(lat), c = Math.cos(lat);
  const sl = Math.sin(lon), cl = Math.cos(lon);
  const n = a / Math.sqrt(1 - e2 * s * s);
  const reference = [(n + origin.alt_amsl) * c * cl, (n + origin.alt_amsl) * c * sl,
    (n * (1 - e2) + origin.alt_amsl) * s];
  return { s, c, sl, cl, reference };
}

export function llaToEnu(origin: Origin, lat: number, lon: number, altitude = origin.alt_amsl): Point {
  const { s, c, sl, cl, reference } = basis(origin);
  const latitude = lat * rad, longitude = lon * rad;
  const sinLat = Math.sin(latitude), cosLat = Math.cos(latitude);
  const n = a / Math.sqrt(1 - e2 * sinLat * sinLat);
  const dx = (n + altitude) * cosLat * Math.cos(longitude) - reference[0];
  const dy = (n + altitude) * cosLat * Math.sin(longitude) - reference[1];
  const dz = (n * (1 - e2) + altitude) * sinLat - reference[2];
  return { x: -sl * dx + cl * dy, y: -s * cl * dx - s * sl * dy + c * dz, z: c * cl * dx + c * sl * dy + s * dz };
}

export function enuToLla(origin: Origin, point: Point): [number, number, number] {
  const { s, c, sl, cl, reference } = basis(origin);
  const x = reference[0] - sl * point.x - s * cl * point.y + c * cl * point.z;
  const y = reference[1] + cl * point.x - s * sl * point.y + c * sl * point.z;
  const z = reference[2] + c * point.y + s * point.z;
  const p = Math.hypot(x, y);
  let lat = Math.atan2(z, p * (1 - e2));
  for (let i = 0; i < 5; i++) {
    const sinLat = Math.sin(lat);
    const n = a / Math.sqrt(1 - e2 * sinLat * sinLat);
    lat = Math.atan2(z + e2 * n * sinLat, p);
  }
  const sinLat = Math.sin(lat);
  const altitude = p * Math.cos(lat) + z * sinLat - a * Math.sqrt(1 - e2 * sinLat * sinLat);
  return [lat / rad, Math.atan2(y, x) / rad, altitude];
}

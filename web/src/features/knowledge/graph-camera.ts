// One camera for both views of the graph. With `depth` at 0 it looks straight at the plane, where
// perspective and a flat map are the same picture. With `depth` at 1 it orbits the notes in 3D.
// World and screen both have y down; z points at the viewer.
import { mat4, vec3, vec4 } from "gl-matrix";

import type { Point, Point3 } from "./graph-model";

export interface Camera extends Point3 {
  /** Pixels per layout unit at the point the camera looks at. */
  zoom: number;
  yaw: number;
  pitch: number;
  depth: number;
}
export interface Size {
  width: number;
  height: number;
}
export interface Projected extends Point {
  /** Pixels per layout unit at this distance. */
  scale: number;
  /** Distance from the camera, as a share of the distance to the point it looks at. */
  away: number;
}

/** Seen a little from above, so depth reads at once. */
const HOME_PITCH = 0.25;
const HOME_YAWS = [-0.52, -0.42, -0.32, 0.32, 0.42, 0.52];
export const MIN_ZOOM = 0.06;
export const MAX_ZOOM = 4.5;
const MAX_PITCH = 1.35;
/** Nothing closer than this share of the viewing distance is drawn. */
export const NEAR = 0.14;

/** Focal length in pixels: about 47 degrees across the longer side. */
const focal = ({ width, height }: Size) => 1.15 * Math.max(width, height, 1);

/** Orbit only: turns a direction in the layout into one facing the viewer. */
export function orientation({ yaw, pitch, depth }: Pick<Camera, "yaw" | "pitch" | "depth">): mat4 {
  const m = mat4.fromXRotation(mat4.create(), -pitch * depth);
  return mat4.rotateY(m, m, yaw * depth);
}

/** A function that puts layout points on the screen. Make one per frame. */
export function projector(camera: Camera, size: Size): (p: Point3) => Projected {
  const { width, height } = size;
  const f = focal(size);
  const distance = f / camera.zoom;
  const view = mat4.fromTranslation(mat4.create(), [0, 0, -distance]);
  mat4.multiply(view, view, orientation(camera));
  mat4.scale(view, view, [1, 1, camera.depth]);
  mat4.translate(view, view, [-camera.x, -camera.y, -camera.z]);
  const lens = mat4.perspective(mat4.create(), 2 * Math.atan(height / 2 / f), width / height, distance * 0.01, distance * 100);
  mat4.multiply(lens, lens, view);
  const clip = vec4.create();
  return (p) => {
    vec4.set(clip, p.x, p.y, p.z, 1);
    vec4.transformMat4(clip, clip, lens);
    const w = clip[3];
    return {
      x: ((clip[0] / w + 1) * width) / 2,
      y: ((clip[1] / w + 1) * height) / 2,
      scale: f / w,
      away: w / distance,
    };
  };
}

/** The layout movement behind a movement of dx, dy pixels, in the plane facing the camera. */
export function unproject(camera: Camera, dx: number, dy: number, scale = camera.zoom): Point3 {
  const move = vec3.fromValues(dx / scale, dy / scale, 0);
  vec3.transformMat4(move, move, mat4.transpose(mat4.create(), orientation(camera)));
  // The flat view has no depth to move along.
  return { x: move[0], y: move[1], z: camera.depth ? move[2] / camera.depth : 0 };
}

/** Turn the scene as if the pointer had hold of its near side. Never past upright. */
export function orbit(camera: Camera, dx: number, dy: number): Camera {
  return {
    ...camera,
    yaw: (camera.yaw + dx * 0.0062) % (Math.PI * 2),
    pitch: Math.max(-MAX_PITCH, Math.min(MAX_PITCH, camera.pitch + dy * 0.0062)),
  };
}

/**
 * The angle a graph opens at: to one side and slightly above. Of a few such angles it takes the one
 * that keeps the notes furthest apart on screen, judged by the heaviest ones when there are many.
 */
export function homeAngle(points: readonly (Point3 & { r: number })[]) {
  const main = [...points].sort((a, b) => b.r - a.r).slice(0, 60);
  const crowding = (yaw: number) => {
    const turn = orientation({ yaw, pitch: HOME_PITCH, depth: 1 });
    const seen = main.map((p) => vec3.transformMat4(vec3.create(), [p.x, p.y, p.z], turn));
    let sum = 0;
    for (let i = 0; i < seen.length; i++)
      for (let j = 0; j < i; j++) {
        // Titles are wide, so notes side by side need more room than notes above each other.
        const dx = (seen[i][0] - seen[j][0]) / 2;
        const dy = seen[i][1] - seen[j][1];
        sum += (main[i].r * main[j].r) / (dx * dx + dy * dy + 100);
      }
    return sum;
  };
  const scores = HOME_YAWS.map(crowding);
  return { yaw: HOME_YAWS[scores.indexOf(Math.min(...scores))], pitch: HOME_PITCH };
}

/** Closest 3D view, at the current angle, that holds every note inside the margins. */
export function frame(
  camera: Camera,
  size: Size,
  points: readonly (Point3 & { r: number })[],
  margin: Point,
  maxZoom: number,
): Camera {
  if (!points.length) return camera;
  const f = focal(size);
  const turn = orientation(camera);
  const seen = points.map((p) => {
    const v = vec3.transformMat4(vec3.create(), [p.x, p.y, p.z * camera.depth], turn);
    return { x: v[0], y: v[1], z: v[2], r: p.r };
  });
  // Along each axis the two edges of the view are planes through the camera. Slide them onto the
  // outermost notes: where they cross gives the centre and the distance, with no search.
  const axis = (key: "x" | "y", half: number) => {
    const slope = Math.max(24, half) / f;
    const high = Math.max(...seen.map((p) => p[key] + p.r + p.z * slope));
    const low = Math.min(...seen.map((p) => p[key] - p.r - p.z * slope));
    return { center: (high + low) / 2, reach: (high - low) / 2 / slope };
  };
  const x = axis("x", size.width / 2 - margin.x);
  const y = axis("y", size.height / 2 - margin.y);
  const middle = (Math.min(...seen.map((p) => p.z)) + Math.max(...seen.map((p) => p.z))) / 2;
  const target = vec3.fromValues(x.center, y.center, middle);
  vec3.transformMat4(target, target, mat4.transpose(turn, turn));
  const zoom = Math.max(MIN_ZOOM, Math.min(maxZoom, f / Math.max(x.reach - middle, y.reach - middle)));
  return { ...camera, x: target[0], y: target[1], z: camera.depth ? target[2] / camera.depth : 0, zoom };
}

/** Part of the way from one view to another; zoom changes by ratio so it feels even. */
export function between(a: Camera, b: Camera, t: number): Camera {
  const mix = (from: number, to: number) => from + (to - from) * t;
  // The short way round.
  const turn = Math.atan2(Math.sin(b.yaw - a.yaw), Math.cos(b.yaw - a.yaw));
  return {
    x: mix(a.x, b.x),
    y: mix(a.y, b.y),
    z: mix(a.z, b.z),
    zoom: a.zoom * (b.zoom / a.zoom) ** t,
    yaw: a.yaw + turn * t,
    pitch: mix(a.pitch, b.pitch),
    depth: mix(a.depth, b.depth),
  };
}

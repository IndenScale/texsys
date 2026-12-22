/** Z-up in millimetres for the verified envelopes. Independent glTF uses metres and Y-up. */
import * as T from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { type Row } from "./base";

export const layers: Record<string, [string, string, number]> = {
  base: ["底板", "#36515b", -1.4],
  pcb: ["电路板", "#247969", -0.6],
  plate: ["定位板", "#b2c4ce", 0.2],
  switch: ["轴体", "#c78a46", 1],
  cap: ["键帽", "#dce6ea", 2.25],
  rack: ["机柜", "#294558", 0],
  ups: ["UPS", "#45688b", 0],
  cdu: ["CDU", "#198371", 0],
  tank: ["水箱", "#9bb9c7", 0],
  power: ["供电", "#ad7031", 1.25],
  supply: ["供液", "#1976b6", 0.6],
  return: ["回液", "#b23b5c", -0.4],
};
export type ViewState = {
  selected: string;
  hidden: Set<string>;
  isolate: boolean;
  transparent: boolean;
  explode: number;
  section: number;
  press: number;
};
type Ref = {
  box: Row;
  node: T.Group;
  faces: T.MeshStandardMaterial;
  lines: T.LineBasicMaterial;
  home: number;
};
const rectangle = (p: T.Path, w: number, h: number, x = 0, y = 0) => {
  p.moveTo(x - w / 2, y - h / 2);
  p.lineTo(x + w / 2, y - h / 2);
  p.lineTo(x + w / 2, y + h / 2);
  p.lineTo(x - w / 2, y + h / 2);
  p.closePath();
};
function geometry(r: Row, flip: number): T.BufferGeometry {
  const [w, h, z] = r.size_mm;
  if (r.mounts?.length || r.cuts?.length) {
    const outer = new T.Shape();
    rectangle(outer, w, h);
    const [x, y] = r.center_mm;
    for (const [u, v, d] of r.cuts ?? []) {
      const k = new T.Path();
      rectangle(k, d, d, u - x, flip * (v - y));
      outer.holes.push(k);
    }
    for (const [u, v, radius] of r.mounts ?? []) {
      const k = new T.Path();
      k.absarc(u - x, flip * (v - y), radius, 0, 2 * Math.PI, true);
      outer.holes.push(k);
    }
    return new T.ExtrudeGeometry(outer, {
      depth: z,
      curveSegments: 24,
      bevelEnabled: false,
    }).translate(0, 0, -z / 2);
  }
  if (["supply", "return", "power"].includes(r.layer)) {
    const long = Math.max(w, h, z);
    const diameter = Math.min(w, h, z);
    const body = new T.CylinderGeometry(diameter / 2, diameter / 2, long, 20, 1);
    if (long === w) body.rotateZ(Math.PI / 2);
    else if (long === z) body.rotateX(Math.PI / 2);
    return body;
  }
  if (r.layer === "cap") return new RoundedBoxGeometry(w, h, z, 4, Math.min(w, h, z) * 0.14);
  return new T.BoxGeometry(w, h, z);
}
function legend(text: string, size: number) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 256;
  const ctx = canvas.getContext("2d")!;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = "600 106px system-ui";
  ctx.fillStyle = "#152f37";
  ctx.fillText(text, 128, 129, 242);
  const map = new T.CanvasTexture(canvas);
  map.colorSpace = T.SRGBColorSpace;
  map.anisotropy = 4;
  const ink = new T.Mesh(
    new T.PlaneGeometry(size, size),
    new T.MeshBasicMaterial({ map, transparent: true, depthWrite: false }),
  );
  return ink;
}
function clear(scene: T.Object3D) {
  const parts = new Set<T.Material>();
  scene.traverse((o) => {
    if (o instanceof T.Mesh || o instanceof T.LineSegments || o instanceof T.Line) {
      o.geometry.dispose();
      for (const m of Array.isArray(o.material) ? o.material : [o.material]) parts.add(m);
    }
  });
  parts.forEach((m) => {
    for (const v of Object.values(m)) if (v instanceof T.Texture) v.dispose();
    m.dispose();
  });
  scene.clear();
}
export class CadScene {
  readonly renderer: T.WebGLRenderer;
  readonly camera = new T.PerspectiveCamera(34, 1, 0.01, 1e6);
  readonly orbit: OrbitControls;
  private readonly scene = new T.Scene();
  private readonly root = new T.Group();
  private bounds = new T.Box3();
  private readonly parts: Ref[] = [];
  private readonly surface: T.Mesh[] = [];
  private readonly resize: ResizeObserver;
  private readonly cut = new T.Plane(new T.Vector3(0, 1, 0));
  private scale = 1;
  private isGlb = false;
  private dead = false;
  private key = false;
  private begin = new T.Vector2(-1, -1);
  private pointer = new T.Vector2();
  private ray = new T.Raycaster();
  constructor(
    private host: HTMLElement,
    private choose: (target: string) => void,
    private error: () => void,
  ) {
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("webgl2", { antialias: true, alpha: true });
    if (!context) throw Error("3D 不可用");
    this.renderer = new T.WebGLRenderer({ canvas, context, antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
    this.renderer.localClippingEnabled = false;
    const sun = new T.DirectionalLight(0xfffaf4, 2.1);
    const fill = new T.DirectionalLight(0xcbe4ff, 1.15);
    sun.position.set(-3, -3, 5);
    fill.position.set(3, 2, 1);
    this.scene.add(this.root, sun, fill, new T.HemisphereLight(0xffffff, 0xc2ced2, 1.72));
    this.camera.up.set(0, 0, 1);
    this.camera.position.set(2, -3, 3);
    this.orbit = new OrbitControls(this.camera, canvas);
    this.orbit.addEventListener("change", this.paint);
    this.orbit.zoomToCursor = true;
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "img");
    canvas.setAttribute(
      "aria-label",
      "三维视图。拖动或用方向键旋转，滚轮或加减键缩放，Home 键复位。",
    );
    canvas.onkeydown = (e) => {
      if (e.key === "Home") this.frame("iso");
      else if (e.key === "+" || e.key === "=") this.zoom(1 / 1.24);
      else if (e.key === "-") this.zoom(1.24);
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight")
        this.orbit.rotateLeft((e.key === "ArrowLeft" ? 1 : -1) * 0.14);
      else if (e.key === "ArrowUp" || e.key === "ArrowDown")
        this.orbit.rotateUp((e.key === "ArrowUp" ? 1 : -1) * 0.14);
      else return;
      this.orbit.update();
      e.preventDefault();
    };
    canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      if (!this.dead) this.error();
    });
    canvas.onpointerdown = (e) => this.begin.set(e.clientX, e.clientY);
    canvas.onpointerup = (e) => {
      if (
        e.button !== 0 ||
        this.isGlb ||
        this.begin.distanceTo(this.pointer.set(e.clientX, e.clientY)) > 5
      )
        return;
      const r = canvas.getBoundingClientRect();
      this.pointer.set(
        (2 * (e.clientX - r.left)) / r.width - 1,
        1 - (2 * (e.clientY - r.top)) / r.height,
      );
      this.ray.setFromCamera(this.pointer, this.camera);
      const hit = this.ray
        .intersectObjects(this.surface, false)
        .find(
          (m) =>
            m.object.parent?.visible &&
            this.renderer.clippingPlanes.every((pl) => pl.distanceToPoint(m.point) >= 0),
        );
      if (hit) this.choose(String(hit.object.userData.target));
    };
    host.replaceChildren(canvas);
    this.resize = new ResizeObserver(() => this.fitSize());
    this.resize.observe(host);
    this.fitSize();
  }
  private paint = () => {
    if (!this.dead) this.renderer.render(this.scene, this.camera);
  };
  private fitSize() {
    const w = this.host.clientWidth,
      h = this.host.clientHeight;
    if (!w || !h) return;
    const aspect = this.camera.aspect;
    this.camera.aspect = w / h;
    if (aspect !== this.camera.aspect && this.orbit.target.distanceTo(this.camera.position)) {
      const ratio = Math.min(1, aspect) / Math.min(1, this.camera.aspect);
      this.camera.position.sub(this.orbit.target).multiplyScalar(ratio).add(this.orbit.target);
    }
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    this.paint();
  }
  private reset() {
    clear(this.root);
    this.parts.length = this.surface.length = 0;
    this.bounds.makeEmpty();
    this.renderer.clippingPlanes = [];
    this.isGlb = false;
  }
  setBoxes(boxes: Row[], keyboard: boolean) {
    this.reset();
    this.key = keyboard;
    const flip = keyboard ? -1 : 1;
    for (const box of boxes) {
      const geom = geometry(box, flip),
        color = layers[box.layer][1];
      const faces = new T.MeshStandardMaterial({
        color,
        roughness: 0.6,
        metalness: 0.1,
        side: T.DoubleSide,
      });
      const mesh = new T.Mesh(geom, faces);
      mesh.userData.target = box.target;
      const lines = new T.LineBasicMaterial({ color: 0x1b4550, transparent: true, opacity: 0.4 });
      const outline = new T.LineSegments(new T.EdgesGeometry(geom, 29), lines);
      const node = new T.Group();
      node.add(mesh, outline);
      const [x, y, z] = box.center_mm;
      node.position.set(x, flip * y, z);
      if (box.legend) {
        const stamp = legend(box.legend, Math.min(box.size_mm[0], box.size_mm[1]) * 0.7);
        stamp.position.z = box.size_mm[2] / 2 + 0.008;
        node.add(stamp);
      }
      this.surface.push(mesh);
      this.root.add(node);
      this.parts.push({ box, node, faces, lines, home: z });
    }
    this.bounds.setFromObject(this.root, true);
    this.scale = this.bounds.getSize(new T.Vector3()).length();
    const mid = this.bounds.getCenter(new T.Vector3());
    const floor = new T.GridHelper(this.scale * 1.5, 24, 0x90a8b5, 0x96aebd);
    floor.material.transparent = true;
    floor.material.opacity = 0.21;
    floor.rotation.x = Math.PI / 2;
    floor.position.set(mid.x, mid.y, this.bounds.min.z - 0.02 * this.scale);
    this.root.add(floor);
    this.frame("iso");
  }
  async importGlb(bytes: Uint8Array) {
    const data = bytes.slice().buffer;
    const v = new DataView(data);
    if (
      v.getUint32(0, true) !== 0x46546c67 ||
      v.getUint32(4, true) !== 2 ||
      v.getUint32(8, true) !== data.byteLength
    )
      throw Error("GLB 文件头不完整");
    const json = JSON.parse(
      new TextDecoder().decode(new Uint8Array(data, 20, v.getUint32(12, true))),
    );
    for (const item of [...json.buffers, ...(json.images ?? [])])
      if (item.uri) throw Error("外部资源未封存");
    const { scene } = await new GLTFLoader().parseAsync(data, "");
    if (this.dead) {
      clear(scene);
      return;
    }
    this.reset();
    this.isGlb = true;
    scene.rotation.x = Math.PI / 2;
    scene.scale.setScalar(1000);
    this.root.add(scene);
    this.bounds.setFromObject(this.root, true);
    this.scale = this.bounds.getSize(new T.Vector3()).length();
    this.frame("iso");
    return this.bounds.getSize(new T.Vector3()).toArray();
  }
  update(v: ViewState) {
    if (this.dead || this.isGlb) return;
    const cut = v.section / 100;
    this.cut.constant = -this.bounds.max.y + cut * (this.bounds.max.y - this.bounds.min.y);
    this.renderer.clippingPlanes = cut < 1 ? [this.cut] : [];
    let shown = 0;
    for (const { box, node, home, faces, lines } of this.parts) {
      const selected = box.target === v.selected;
      node.visible = (!v.isolate || selected) && !v.hidden.has(box.layer);
      if (node.visible) shown++;
      const see = v.transparent && !selected;
      const offset = (v.explode / 100) * this.scale * 0.09 * layers[box.layer][2];
      node.position.z = home + offset - (selected ? ((box.travel_mm ?? 0) * v.press) / 100 : 0);
      faces.emissive.set(selected ? 0x194839 : 0);
      faces.transparent = see;
      faces.opacity = see ? 0.17 : 1;
      faces.depthWrite = !see;
      lines.color.set(selected ? 0x028677 : 0x1b4550);
      lines.opacity = selected ? 1 : see ? 0.15 : 0.4;
      if (node.children[2]) node.children[2].visible = !see;
    }
    this.host.dataset.visible = String(shown);
    this.paint();
  }
  zoom(factor: number) {
    this.camera.position.sub(this.orbit.target).multiplyScalar(factor).add(this.orbit.target);
    this.orbit.update();
    this.paint();
  }
  frame(mode: string, target?: string) {
    let frame = this.bounds.clone();
    const view = this.key && !this.isGlb ? [0.48, -1, 0.88] : [0.68, -1, 0.71];
    if (!this.isGlb) {
      const detail = new T.Box3();
      for (const part of this.parts)
        if (part.node.visible && (!target || part.box.target === target))
          detail.expandByObject(part.node, true);
      if (!detail.isEmpty()) frame = detail;
    }
    const center = frame.getCenter(new T.Vector3());
    const direction = new T.Vector3(
      ...(mode === "top"
        ? [0, -0.0001, 1]
        : mode === "front"
          ? [0, -1, 0]
          : mode === "back"
            ? [-0.1, 0.4, -1]
            : view),
    ).normalize();
    const cross = new T.Vector3().crossVectors(direction, this.camera.up).normalize();
    const vertical = new T.Vector3().crossVectors(cross, direction).normalize();
    const span = frame.getSize(new T.Vector3()).multiplyScalar(0.5);
    const tan = Math.tan((this.camera.fov * Math.PI) / 360);
    let distance = 0;
    for (const i of [-1, 1])
      for (const j of [-1, 1])
        for (const k of [-1, 1]) {
          const p = new T.Vector3(i, j, k).multiply(span);
          const radius = Math.max(
            Math.abs(p.dot(cross)) / this.camera.aspect,
            Math.abs(p.dot(vertical)),
          );
          distance = Math.max(distance, p.dot(direction) + (1.12 * radius) / tan);
        }
    this.camera.near = this.scale / 180;
    this.camera.far = this.scale * 36;
    this.camera.updateProjectionMatrix();
    this.orbit.minDistance = this.scale * 0.012;
    this.orbit.maxDistance = this.scale * 16;
    this.orbit.target.copy(center);
    this.camera.position.copy(direction).multiplyScalar(distance).add(center);
    this.orbit.update();
    this.paint();
  }
  dispose() {
    this.dead = true;
    this.resize.disconnect();
    this.orbit.removeEventListener("change", this.paint);
    this.orbit.dispose();
    clear(this.scene);
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
  }
}

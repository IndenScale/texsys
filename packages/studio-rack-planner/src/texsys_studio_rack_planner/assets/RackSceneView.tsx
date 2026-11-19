import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Box3,
  BoxGeometry,
  BufferGeometry,
  Color,
  DirectionalLight,
  DoubleSide,
  EdgesGeometry,
  GridHelper,
  Group,
  HemisphereLight,
  Line,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshLambertMaterial,
  OrthographicCamera,
  PerspectiveCamera,
  Raycaster,
  Scene,
  Vector2,
  Vector3,
  WebGLRenderer,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { t } from "../../../../../src/texsys/assets/studio/i18n";
import { Icon } from "../../../../../src/texsys/assets/studio/ui";
import { usePreviewSize } from "../../../../../src/texsys/assets/studio/use-preview-size";
import {
  parsePduId,
  type Inputs,
  type Kind,
  type Plan,
  type ResolvedSelection,
  type Selection,
} from "./planner";
import { buildRackScene, type BoxSpec, type RackSceneModel, type Vec3 } from "./scene";

export type CameraPreset = "iso" | "front" | "rear" | "top";
export type CableLayerMode = "all" | "linked" | "network" | "power" | "none";

export type CameraPose = {
  eye: Vec3;
  target: Vec3;
  zoom: number;
  ortho: boolean;
  fitDistance: number;
  span: number;
  fitSignature: string;
};

export type SceneViewState = {
  preset?: CameraPreset;
  cableMode: CableLayerMode;
  showReserve: boolean;
  showEnclosure: boolean;
  cameraPose?: CameraPose;
};

export const defaultSceneViewState: SceneViewState = {
  preset: "iso",
  cableMode: "all",
  showReserve: true,
  showEnclosure: false,
};

type PickMeta = {
  pickId: string;
  rackId: string;
  deviceId?: string;
  kind: "rack" | "device" | "pdu";
  baseColor: number;
  hasIssue?: boolean;
};

type HoverTip = {
  x: number;
  y: number;
  head: string;
  meta: string;
};

const MIN_ZOOM = 0.2;
const MAX_ZOOM = 6;

const presetLabels: Record<CameraPreset, string> = {
  iso: "等轴测",
  front: "冷通道正视",
  rear: "热通道背视",
  top: "俯视走线",
};

const kindLabels: Record<Kind, string> = {
  server1: "1U 服务器",
  server2: "2U 服务器",
  data: "业务交换机",
  management: "管理交换机",
};

const kindColors: Record<Kind, number> = {
  server1: 0x4d677e,
  server2: 0x3b5369,
  data: 0x246e79,
  management: 0x76668c,
};

const presetVectors: Record<CameraPreset, Vector3> = {
  iso: new Vector3(1.05, -1.55, 0.82),
  front: new Vector3(0, -1, 0.04),
  rear: new Vector3(0, 1, 0.06),
  top: new Vector3(0, -0.001, 1),
};

const moveKeys = new Set(["KeyW", "KeyA", "KeyS", "KeyD", "KeyQ", "KeyE"]);
const turnKeys = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"]);
const zUp = new Vector3(0, 0, 1);

function cableColor(kind: "data" | "management" | "power", medium: string, feedIndex?: 0 | 1) {
  if (kind === "power") return feedIndex === 1 ? 0xb8892e : 0xd66b32;
  if (kind === "management") return 0x8960b5;
  return medium === "om4" ? 0x0ea4bf : 0x3678bf;
}

function specBox3(spec: BoxSpec): Box3 {
  const [cx, cy, cz] = spec.center;
  const [sx, sy, sz] = spec.size;
  return new Box3(
    new Vector3(cx - sx / 2, cy - sy / 2, cz - sz / 2),
    new Vector3(cx + sx / 2, cy + sy / 2, cz + sz / 2),
  );
}

type Appearance = "normal" | "selected" | "selected-issue" | "hovered" | "linked";

class RackSceneEngine {
  private readonly renderer: WebGLRenderer;
  private readonly scene = new Scene();
  private readonly world = new Group();
  private readonly reserveGroup = new Group();
  private readonly enclosureGroup = new Group();
  private readonly cableGroup = new Group();
  private readonly grid: GridHelper;
  private readonly unitBox = new BoxGeometry(1, 1, 1);
  private readonly unitEdges = new EdgesGeometry(this.unitBox);
  private readonly meshMaterials = new Map<string, MeshLambertMaterial>();
  private readonly lineMaterials = new Map<string, LineBasicMaterial>();
  private readonly cableGeometries: BufferGeometry[] = [];
  private readonly perspective = new PerspectiveCamera(46, 1, 0.02, 200);
  private readonly orthographic = new OrthographicCamera(-1, 1, 1, -1, 0.02, 200);
  private camera: PerspectiveCamera | OrthographicCamera = this.perspective;
  private controls?: OrbitControls;
  private readonly raycaster = new Raycaster();
  private readonly target = new Vector3();
  private readonly bounds = new Box3();
  private readonly pickMeshes: Mesh[] = [];
  private readonly objectBounds = new Map<string, Box3>();
  private readonly selectableMeshes = new Map<
    string,
    {
      mesh: Mesh<BufferGeometry, MeshLambertMaterial>;
      edges?: LineSegments<BufferGeometry, LineBasicMaterial>;
      baseColor: number;
      baseEdgeColor?: number;
      hasIssue: boolean;
    }[]
  >();
  private readonly cableLines: {
    line: Line<BufferGeometry, LineBasicMaterial>;
    baseColor: number;
    kind: "data" | "management" | "power";
    fromId: string;
    toId: string;
    fromRack: string;
    toRack: string;
  }[] = [];
  private width = 0;
  private height = 0;
  private span = 2.4;
  private fitDistance = 2.4;
  private initialFitted = false;
  private fitSignature = "";
  private pendingRestore?: CameraPose;
  private drawFrame = 0;
  private walkFrame = 0;
  private lastStep = 0;
  private readonly keys = new Set<string>();
  private selectedId = "";
  private selectedRack = "";
  private hoveredId = "";
  private linkedIds: ReadonlySet<string> = new Set();
  private cableMode: CableLayerMode = "all";
  private programmaticMove = false;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly onCameraRender: () => void,
    private readonly onScaleChange: (scale: number) => void,
    private readonly onUserOrbit: () => void,
    private readonly onPointerMoveClear: () => void,
  ) {
    this.renderer = new WebGLRenderer({ canvas, antialias: true, alpha: false });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.scene.background = new Color(0xe9eff2);
    this.perspective.up.copy(zUp);
    this.orthographic.up.copy(zUp);

    this.grid = new GridHelper(12, 20, 0x9ab0ba, 0xcad7dd);
    this.grid.rotation.x = Math.PI / 2;
    const gridMat = this.grid.material as LineBasicMaterial;
    gridMat.transparent = true;
    gridMat.opacity = 0.58;

    const hemi = new HemisphereLight(0xf6fafe, 0x7d8f99, 1.95);
    const frontSun = new DirectionalLight(0xffffff, 1.75);
    frontSun.position.set(8, -12, 16);
    const rearFill = new DirectionalLight(0xebf3f8, 1.15);
    rearFill.position.set(-7, 11, 12);

    this.scene.add(this.grid, this.world, hemi, frontSun, rearFill);
    this.world.add(this.reserveGroup, this.enclosureGroup, this.cableGroup);
    this.attachControls();
  }

  private getMeshMaterial(color: number, opacity = 1, appearance: Appearance = "normal") {
    const key = `${color.toString(16)}:${opacity}:${appearance}`;
    const cached = this.meshMaterials.get(key);
    if (cached) return cached;
    const transparent = opacity < 1;
    let hex = color;
    let emissive = 0x000000;
    let emissiveIntensity = 0;
    if (appearance === "selected") {
      hex = 0x137f76;
      emissive = 0x0c423d;
      emissiveIntensity = 0.55;
    } else if (appearance === "selected-issue") {
      hex = 0xb05421;
      emissive = 0x45220d;
      emissiveIntensity = 0.45;
    } else if (appearance === "hovered") {
      hex = 0x2d9b8e;
      emissive = 0x0e3d37;
      emissiveIntensity = 0.4;
    } else if (appearance === "linked") {
      emissive = 0x135952;
      emissiveIntensity = 0.36;
    }
    const mat = new MeshLambertMaterial({
      color: hex,
      emissive,
      emissiveIntensity,
      transparent,
      opacity,
      depthWrite: !transparent,
      ...(transparent ? { side: DoubleSide } : {}),
    });
    this.meshMaterials.set(key, mat);
    return mat;
  }

  private getLineMaterial(color: number, opacity: number) {
    const rounded = Math.round(opacity * 100) / 100;
    const key = `${color.toString(16)}:${rounded}`;
    const cached = this.lineMaterials.get(key);
    if (cached) return cached;
    const transparent = rounded < 1;
    const mat = new LineBasicMaterial({
      color,
      transparent,
      opacity: rounded,
    });
    this.lineMaterials.set(key, mat);
    return mat;
  }

  private clearModel() {
    for (const g of this.cableGeometries) g.dispose();
    this.cableGeometries.length = 0;
    this.pickMeshes.length = 0;
    this.objectBounds.clear();
    this.selectableMeshes.clear();
    this.cableLines.length = 0;
    this.reserveGroup.clear();
    this.enclosureGroup.clear();
    this.cableGroup.clear();
    for (const child of [...this.world.children]) {
      if (
        child !== this.reserveGroup &&
        child !== this.enclosureGroup &&
        child !== this.cableGroup
      ) {
        this.world.remove(child);
      }
    }
  }

  private addBox(
    parent: Group,
    spec: BoxSpec,
    color: number,
    options: {
      opacity?: number;
      edges?: number;
      pick?: PickMeta;
      boundKey?: string;
    } = {},
  ) {
    const opacity = options.opacity ?? 1;
    const mat = this.getMeshMaterial(color, opacity, "normal");
    const mesh = new Mesh(this.unitBox, mat);
    mesh.position.set(...spec.center);
    mesh.scale.set(...spec.size);
    parent.add(mesh);

    let lines: LineSegments<BufferGeometry, LineBasicMaterial> | undefined;
    if (options.edges !== undefined) {
      const edgeOpacity = opacity < 1 ? Math.min(0.65, opacity + 0.25) : 0.72;
      lines = new LineSegments(this.unitEdges, this.getLineMaterial(options.edges, edgeOpacity));
      lines.position.set(...spec.center);
      lines.scale.set(...spec.size);
      parent.add(lines);
    }

    if (options.boundKey) {
      const box = specBox3(spec);
      const existing = this.objectBounds.get(options.boundKey);
      if (existing) existing.union(box);
      else this.objectBounds.set(options.boundKey, box);
    }

    if (options.pick) {
      mesh.userData = options.pick;
      this.pickMeshes.push(mesh);
      const list = this.selectableMeshes.get(options.pick.pickId) ?? [];
      list.push({
        mesh,
        edges: lines,
        baseColor: options.pick.baseColor,
        baseEdgeColor: options.edges,
        hasIssue: !!options.pick.hasIssue,
      });
      this.selectableMeshes.set(options.pick.pickId, list);
    }
    return mesh;
  }

  setInitialPose(pose?: CameraPose) {
    this.pendingRestore = pose;
  }

  capturePose(): CameraPose {
    return {
      eye: this.camera.position.toArray(),
      target: this.target.toArray(),
      zoom: this.orthographic.zoom,
      ortho: this.camera === this.orthographic,
      fitDistance: this.fitDistance,
      span: this.span,
      fitSignature: this.fitSignature,
    };
  }

  private restorePose(pose: CameraPose) {
    this.programmaticMove = true;
    this.camera = pose.ortho ? this.orthographic : this.perspective;
    this.span = pose.span;
    this.fitDistance = pose.fitDistance;
    this.orthographic.zoom = pose.zoom;
    this.target.set(...pose.target);
    this.camera.position.set(...pose.eye);
    this.camera.near = 0.02;
    this.camera.far = Math.max(120, this.fitDistance * 25);
    this.camera.lookAt(this.target);
    this.updateProjection();
    this.attachControls();
    this.onScaleChange(this.zoomScale());
    this.programmaticMove = false;
    this.draw();
  }

  load(model: RackSceneModel) {
    this.clearModel();
    this.bounds.set(new Vector3(...model.focusBounds.min), new Vector3(...model.focusBounds.max));

    const span = Math.max(model.rowWidth + 2.2, 4.2);
    this.grid.scale.setScalar(span / 12);

    this.addBox(this.world, model.coldAisle, 0xd4e8ee, { opacity: 0.72, edges: 0x9cc2ce });
    this.addBox(this.world, model.hotAisle, 0xefe1d4, { opacity: 0.68, edges: 0xd0b39b });

    if (model.cableTray) {
      this.addBox(this.world, model.cableTray.railLeft, 0x677c89, { edges: 0x455864 });
      this.addBox(this.world, model.cableTray.railRight, 0x677c89, { edges: 0x455864 });
      for (const rung of model.cableTray.rungs) {
        this.addBox(this.world, rung, 0x7e929e);
      }
      for (const riser of model.cableTray.risers) {
        this.addBox(this.world, riser, 0x566b78, { opacity: 0.42, edges: 0x435763 });
      }
    }

    for (const rack of model.racks) {
      const frameColor = rack.hasIssue ? 0x6e4326 : rack.role === "head" ? 0x284551 : 0x2f434e;
      const edgeColor = rack.hasIssue ? 0x9c5525 : 0x1e2e37;
      const rackPick: PickMeta = {
        pickId: rack.id,
        rackId: rack.id,
        kind: "rack",
        baseColor: frameColor,
        hasIssue: rack.hasIssue,
      };

      this.addBox(this.world, rack.plinth, 0x24343d, {
        edges: edgeColor,
        pick: { ...rackPick, baseColor: 0x24343d },
        boundKey: rack.id,
      });
      this.addBox(this.world, rack.topCap, frameColor, {
        edges: edgeColor,
        pick: rackPick,
        boundKey: rack.id,
      });

      const [ix, iy, iz] = rack.interior.center;
      const [iw, id, ih] = rack.interior.size;
      const postSize: Vec3 = [0.028, 0.028, ih];
      for (const sx of [-1, 1]) {
        for (const sy of [-1, 1]) {
          this.addBox(
            this.world,
            {
              center: [ix + sx * (iw / 2 - 0.008), iy + sy * (id / 2 - 0.008), iz],
              size: postSize,
            },
            0x3c525f,
            {
              edges: edgeColor,
              pick: { ...rackPick, baseColor: 0x3c525f },
              boundKey: rack.id,
            },
          );
        }
      }

      for (const sx of [-1, 1]) {
        for (const ry of [-0.475, 0.28]) {
          this.addBox(
            this.world,
            { center: [ix + sx * 0.246, ry, iz], size: [0.012, 0.014, ih] },
            0x7e929e,
          );
        }
      }

      for (const sx of [-1, 1]) {
        this.addBox(
          this.enclosureGroup,
          {
            center: [ix + sx * (iw / 2 + 0.004), iy, iz],
            size: [0.006, id - 0.04, ih - 0.02],
          },
          0xbcd0d8,
          { opacity: 0.18, edges: 0x8fa6b0 },
        );
      }

      if (rack.reserve) {
        this.addBox(this.reserveGroup, rack.reserve, 0x8ab8bf, {
          opacity: 0.17,
          edges: 0x5c8b94,
        });
      }

      for (const dev of rack.devices) {
        const base = kindColors[dev.kind];
        const devPick: PickMeta = {
          pickId: dev.id,
          rackId: rack.id,
          deviceId: dev.id,
          kind: "device",
          baseColor: base,
          hasIssue: dev.hasIssue,
        };
        this.addBox(this.world, dev.chassis, base, {
          edges: dev.hasIssue ? 0xb85627 : 0x223643,
          pick: devPick,
          boundKey: dev.id,
        });
        const bezelColor =
          dev.kind === "data"
            ? 0x1b5660
            : dev.kind === "management"
              ? 0x5f5074
              : dev.kind === "server2"
                ? 0x2c4052
                : 0x384f64;
        this.addBox(this.world, dev.bezel, bezelColor, {
          edges: dev.hasIssue ? 0xc8602c : 0x1a2a35,
          pick: { ...devPick, baseColor: bezelColor },
          boundKey: dev.id,
        });

        const [bx, by, bz] = dev.bezel.center;
        this.addBox(
          this.world,
          {
            center: [bx - 0.21, by - 0.006, bz],
            size: [0.022, 0.006, Math.min(0.012, dev.bezel.size[2] * 0.45)],
          },
          dev.hasIssue ? 0xd96b27 : 0x2bb684,
        );
      }

      for (const pdu of rack.pdus) {
        const pduColor = pdu.overloaded ? 0xa84d22 : pdu.feedIndex === 0 ? 0x286f7e : 0x566488;
        const pduPick: PickMeta = {
          pickId: pdu.id,
          rackId: rack.id,
          deviceId: pdu.id,
          kind: "pdu",
          baseColor: pduColor,
          hasIssue: pdu.overloaded,
        };
        this.addBox(this.world, pdu.body, pduColor, {
          edges: pdu.overloaded ? 0xd1662e : 0x1f313c,
          pick: pduPick,
          boundKey: pdu.id,
        });
        this.addBox(
          this.world,
          pdu.meterFill,
          pdu.overloaded ? 0xf08c4b : pdu.feedIndex === 0 ? 0x56c4d4 : 0x8ea2db,
        );
      }
    }

    for (const cable of model.cables) {
      const geom = new BufferGeometry().setFromPoints(cable.points.map((p) => new Vector3(...p)));
      this.cableGeometries.push(geom);
      const baseColor = cableColor(cable.kind, cable.medium, cable.feedIndex);
      const line = new Line(geom, this.getLineMaterial(baseColor, 0.55));
      this.cableGroup.add(line);
      this.cableLines.push({
        line,
        baseColor,
        kind: cable.kind,
        fromId: cable.fromId,
        toId: cable.toId,
        fromRack: cable.fromRack,
        toRack: cable.toRack,
      });
    }

    this.refreshVisualStates();
    const nextSig = `${model.racks.length}:${model.cabinetHeight.toFixed(4)}`;
    const sigChanged = this.fitSignature !== nextSig;
    this.fitSignature = nextSig;

    if (this.width > 0 && this.height > 0) {
      if (this.pendingRestore && this.pendingRestore.fitSignature === nextSig) {
        const saved = this.pendingRestore;
        this.pendingRestore = undefined;
        this.initialFitted = true;
        this.restorePose(saved);
      } else if (!this.initialFitted || sigChanged) {
        this.pendingRestore = undefined;
        const firstFit = !this.initialFitted;
        this.initialFitted = true;
        this.fitBox(this.bounds, firstFit ? "iso" : undefined);
      } else {
        this.draw();
      }
    }
  }

  setLayers(options: { showReserve: boolean; showEnclosure: boolean; cableMode: CableLayerMode }) {
    this.reserveGroup.visible = options.showReserve;
    this.enclosureGroup.visible = options.showEnclosure;
    this.cableMode = options.cableMode;
    this.refreshCables();
    this.draw();
  }

  setHighlight(
    selectedRack: string,
    selectedId: string,
    hoveredId: string,
    linked: ReadonlySet<string>,
  ) {
    this.selectedRack = selectedRack;
    this.selectedId = selectedId;
    this.hoveredId = hoveredId;
    this.linkedIds = linked;
    this.refreshVisualStates();
    this.draw();
  }

  private refreshVisualStates() {
    for (const [id, entries] of this.selectableMeshes) {
      const isSelected = id === this.selectedId || (!this.selectedId && id === this.selectedRack);
      const isHovered = id === this.hoveredId;
      const isLinked = !isSelected && this.selectedId !== "" && this.linkedIds.has(id);
      for (const { mesh, edges, baseColor, baseEdgeColor, hasIssue } of entries) {
        const appearance: Appearance = isSelected
          ? hasIssue
            ? "selected-issue"
            : "selected"
          : isHovered
            ? "hovered"
            : isLinked
              ? "linked"
              : "normal";
        mesh.material = this.getMeshMaterial(baseColor, 1, appearance);
        if (edges && baseEdgeColor !== undefined) {
          edges.material = isSelected
            ? this.getLineMaterial(0x18c9b8, 1)
            : isHovered
              ? this.getLineMaterial(0x37d0bf, 0.95)
              : this.getLineMaterial(baseEdgeColor, 0.72);
        }
      }
    }
    this.refreshCables();
  }

  private refreshCables() {
    this.cableGroup.visible = this.cableMode !== "none";
    if (this.cableMode === "none") return;

    const focusSpecific = !!this.selectedId;
    for (const item of this.cableLines) {
      const layerAllowed =
        this.cableMode === "all" ||
        this.cableMode === "linked" ||
        (this.cableMode === "network" && item.kind !== "power") ||
        (this.cableMode === "power" && item.kind === "power");
      const connectedToSelected = focusSpecific
        ? item.fromId === this.selectedId || item.toId === this.selectedId
        : item.fromRack === this.selectedRack || item.toRack === this.selectedRack;

      if (!layerAllowed || (this.cableMode === "linked" && !connectedToSelected)) {
        item.line.visible = false;
        continue;
      }
      item.line.visible = true;
      const opacity = focusSpecific
        ? connectedToSelected
          ? 0.96
          : 0.14
        : connectedToSelected
          ? 0.68
          : 0.22;
      item.line.material = this.getLineMaterial(item.baseColor, opacity);
    }
  }

  private attachControls() {
    this.controls?.dispose();
    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.target.copy(this.target);
    this.controls.zoomToCursor = true;
    this.controls.enableDamping = false;
    this.controls.minPolarAngle = 0.05;
    this.controls.maxPolarAngle = Math.PI * 0.49;
    this.controls.minDistance = Math.max(0.15, this.fitDistance / MAX_ZOOM);
    this.controls.maxDistance = Math.max(2, this.fitDistance / MIN_ZOOM);
    this.controls.minZoom = MIN_ZOOM;
    this.controls.maxZoom = MAX_ZOOM;
    if (this.camera === this.orthographic) {
      this.controls.enableRotate = false;
    }
    this.controls.addEventListener("change", () => {
      this.target.copy(this.controls!.target);
      this.onPointerMoveClear();
      this.onScaleChange(this.zoomScale());
      if (!this.programmaticMove) this.onUserOrbit();
      this.draw();
    });
    this.programmaticMove = true;
    this.controls.update();
    this.programmaticMove = false;
  }

  resize(width: number, height: number) {
    if (!width || !height) return;
    this.width = width;
    this.height = height;
    this.renderer.setSize(width, height, false);
    this.updateProjection();
    if (!this.initialFitted && !this.bounds.isEmpty()) {
      this.initialFitted = true;
      if (this.pendingRestore && this.pendingRestore.fitSignature === this.fitSignature) {
        const saved = this.pendingRestore;
        this.pendingRestore = undefined;
        this.restorePose(saved);
      } else {
        this.pendingRestore = undefined;
        this.fitPreset("iso");
      }
    } else {
      this.draw();
    }
  }

  private updateProjection() {
    const aspect = this.height ? this.width / this.height : 1;
    this.perspective.aspect = aspect;
    this.perspective.updateProjectionMatrix();
    this.orthographic.top = this.span / 2;
    this.orthographic.bottom = -this.span / 2;
    this.orthographic.left = (-this.span * aspect) / 2;
    this.orthographic.right = (this.span * aspect) / 2;
    this.orthographic.updateProjectionMatrix();
  }

  fitPreset(preset?: CameraPreset) {
    this.fitBox(this.bounds, preset);
  }

  focusId(id: string): CameraPreset | undefined {
    const box = this.objectBounds.get(id);
    if (!box || box.isEmpty()) {
      this.fitBox(this.bounds);
      return undefined;
    }
    const padded = box.clone().expandByScalar(0.18);
    const parsedPdu = parsePduId(id);
    if (parsedPdu) {
      this.fitBox(padded, "rear");
      return "rear";
    }
    if (this.camera === this.orthographic) {
      this.fitBox(padded, "iso");
      return undefined;
    }
    this.fitBox(padded);
    return undefined;
  }

  private fitBox(box: Box3, preset?: CameraPreset) {
    if (!this.width || !this.height || box.isEmpty()) return;
    this.programmaticMove = true;
    const dir = preset
      ? presetVectors[preset].clone().normalize()
      : this.camera.position.clone().sub(this.target).normalize();
    if (dir.lengthSq() === 0) dir.copy(presetVectors.iso).normalize();

    if (preset) {
      this.camera = preset === "top" ? this.orthographic : this.perspective;
    }

    const center = box.getCenter(new Vector3());
    const size = box.getSize(new Vector3());
    // Balance top rack-tag headroom and bottom HUD clearance.
    if (this.camera === this.perspective) {
      center.z -= size.z * 0.025;
    }
    const aspect = Math.max(0.25, this.width / this.height);
    const fovRad = (this.perspective.fov * Math.PI) / 180;
    const halfV = Math.tan(fovRad / 2);
    const halfH = halfV * aspect;
    const projExtent = Math.max(size.x, size.y * 0.85);
    const vDist = (size.z * 0.68 + size.y * 0.24) / halfV;
    const hDist = (projExtent * 0.64) / halfH;
    const distance = Math.max(1.15, vDist, hDist) * 1.12;

    this.span = Math.max(size.x / aspect, size.y, size.z, 0.5) * 1.28;
    this.orthographic.zoom = 1;
    this.target.copy(center);
    this.fitDistance = distance;
    this.camera.position.copy(center).addScaledVector(dir, distance);
    this.camera.near = 0.02;
    this.camera.far = Math.max(120, distance * 25);
    this.camera.lookAt(this.target);
    this.updateProjection();
    this.attachControls();
    this.onScaleChange(1);
    this.programmaticMove = false;
    this.draw();
  }

  zoomScale() {
    if (this.camera === this.orthographic) {
      return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, this.orthographic.zoom));
    }
    const dist = this.camera.position.distanceTo(this.target);
    return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, this.fitDistance / Math.max(dist, 0.001)));
  }

  setZoom(scale: number) {
    this.programmaticMove = true;
    const clamped = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, scale));
    if (this.camera === this.orthographic) {
      this.orthographic.zoom = clamped;
      this.orthographic.updateProjectionMatrix();
    } else {
      const dir = this.camera.position.clone().sub(this.target).normalize();
      if (dir.lengthSq() === 0) dir.copy(presetVectors.iso).normalize();
      this.camera.position.copy(this.target).addScaledVector(dir, this.fitDistance / clamped);
      this.controls?.update();
    }
    this.programmaticMove = false;
    this.onScaleChange(clamped);
    this.draw();
  }

  pick(x: number, y: number): PickMeta | undefined {
    if (!this.width || !this.height) return undefined;
    this.camera.updateMatrixWorld();
    this.raycaster.setFromCamera(
      new Vector2((x / this.width) * 2 - 1, 1 - (y / this.height) * 2),
      this.camera,
    );
    const hits = this.raycaster.intersectObjects(this.pickMeshes, false);
    if (!hits.length) return undefined;
    return hits[0].object.userData as PickMeta;
  }

  project(worldPoint: Vec3): { x: number; y: number; visible: boolean } {
    const v = new Vector3(...worldPoint);
    this.camera.updateMatrixWorld();
    v.project(this.camera);
    const visible = v.z >= -1 && v.z <= 1;
    return {
      x: (v.x * 0.5 + 0.5) * this.width,
      y: (-v.y * 0.5 + 0.5) * this.height,
      visible,
    };
  }

  viewOffset(): Vec3 {
    return this.camera.position.clone().sub(this.target).toArray();
  }

  handleKey(code: string, pressed: boolean): boolean {
    if (!moveKeys.has(code) && !turnKeys.has(code)) return false;
    if (pressed) this.keys.add(code);
    else this.keys.delete(code);
    if (this.keys.size && !this.walkFrame) {
      this.lastStep = performance.now();
      this.walkFrame = requestAnimationFrame(this.stepKeys);
    } else if (!this.keys.size) {
      this.stopKeys();
    }
    return true;
  }

  stopKeys() {
    this.keys.clear();
    if (this.walkFrame) {
      cancelAnimationFrame(this.walkFrame);
      this.walkFrame = 0;
    }
  }

  cancelPendingFrames() {
    this.stopKeys();
    if (this.drawFrame) {
      cancelAnimationFrame(this.drawFrame);
      this.drawFrame = 0;
    }
  }

  private stepKeys = (now: number) => {
    const dt = Math.max(0, Math.min((now - this.lastStep) / 1000, 0.1));
    this.lastStep = now;
    if (dt > 0 && this.keys.size) {
      const right = new Vector3(1, 0, 0).applyQuaternion(this.camera.quaternion);
      const horizRight = right.clone().setZ(0);
      if (horizRight.lengthSq() > 0) horizRight.normalize();
      else horizRight.set(1, 0, 0);
      const forward = new Vector3().crossVectors(zUp, horizRight).normalize();

      const move = new Vector3()
        .addScaledVector(forward, Number(this.keys.has("KeyW")) - Number(this.keys.has("KeyS")))
        .addScaledVector(horizRight, Number(this.keys.has("KeyD")) - Number(this.keys.has("KeyA")))
        .addScaledVector(zUp, Number(this.keys.has("KeyE")) - Number(this.keys.has("KeyQ")));
      if (move.lengthSq() > 0) {
        move.normalize().multiplyScalar(dt * 1.8);
        this.camera.position.add(move);
        this.target.add(move);
        // Clamp target & camera above floor
        if (this.camera.position.z < 0.08) this.camera.position.z = 0.08;
        if (this.target.z < 0) this.target.z = 0;
      }

      const yaw =
        (Number(this.keys.has("ArrowLeft")) - Number(this.keys.has("ArrowRight"))) * dt * 1.4;
      const pitch =
        (Number(this.keys.has("ArrowUp")) - Number(this.keys.has("ArrowDown"))) * dt * 1.1;

      if ((yaw || pitch) && this.camera === this.perspective) {
        const offset = this.camera.position.clone().sub(this.target);
        const radius = Math.max(0.2, offset.length());
        const theta = Math.atan2(offset.y, offset.x) + yaw;
        const currentPhi = Math.acos(Math.max(-1, Math.min(1, offset.z / radius)));
        const nextPhi = Math.max(0.1, Math.min(Math.PI * 0.485, currentPhi - pitch));
        offset.set(
          radius * Math.sin(nextPhi) * Math.cos(theta),
          radius * Math.sin(nextPhi) * Math.sin(theta),
          radius * Math.cos(nextPhi),
        );
        this.camera.position.copy(this.target).add(offset);
        this.camera.lookAt(this.target);
      } else if ((yaw || pitch) && this.camera === this.orthographic) {
        const pan = new Vector3(
          (Number(this.keys.has("ArrowRight")) - Number(this.keys.has("ArrowLeft"))) * dt * 1.2,
          (Number(this.keys.has("ArrowUp")) - Number(this.keys.has("ArrowDown"))) * dt * 1.2,
          0,
        );
        this.camera.position.add(pan);
        this.target.add(pan);
      }

      this.programmaticMove = true;
      if (this.controls) {
        this.controls.target.copy(this.target);
        this.controls.update();
      }
      this.programmaticMove = false;
      this.onUserOrbit();
      this.onPointerMoveClear();
      this.draw();
    }
    if (this.keys.size) this.walkFrame = requestAnimationFrame(this.stepKeys);
  };

  draw() {
    if (this.drawFrame) return;
    this.drawFrame = requestAnimationFrame(() => {
      this.drawFrame = 0;
      this.renderer.render(this.scene, this.camera);
      this.onCameraRender();
    });
  }

  dispose() {
    this.stopKeys();
    if (this.drawFrame) cancelAnimationFrame(this.drawFrame);
    this.controls?.dispose();
    this.clearModel();
    this.unitBox.dispose();
    this.unitEdges.dispose();
    for (const m of this.meshMaterials.values()) m.dispose();
    for (const m of this.lineMaterials.values()) m.dispose();
    this.meshMaterials.clear();
    this.lineMaterials.clear();
    this.grid.geometry.dispose();
    (this.grid.material as LineBasicMaterial).dispose();
    this.renderer.dispose();
  }
}

export function RackSceneView({
  inputs,
  result,
  resolved,
  issueTargets,
  viewState,
  onViewStateChange,
  focusRequest,
  onFocusHandled,
  onSelect,
  onSwitchTo2D,
}: {
  inputs: Inputs;
  result: Plan;
  resolved: ResolvedSelection;
  issueTargets: ReadonlySet<string>;
  viewState: SceneViewState;
  onViewStateChange: (patch: Partial<SceneViewState>) => void;
  focusRequest?: { targetId: string; token: number };
  onFocusHandled?: (token: number) => void;
  onSelect: (selection: Selection) => void;
  onSwitchTo2D: () => void;
}) {
  const { element: canvas, setElement: setCanvas, size } = usePreviewSize<HTMLCanvasElement>();
  const engineRef = useRef<RackSceneEngine | null>(null);
  const badgeRefs = useRef(new Map<string, HTMLButtonElement>());
  const badgeWidthCache = useRef(new Map<string, number>());
  const aisleBadgeRef = useRef<HTMLSpanElement | null>(null);
  const dragState = useRef<{ x: number; y: number; moved: number } | undefined>(undefined);
  const hoverRaf = useRef<number | undefined>(undefined);
  const handledFocusToken = useRef(0);
  const viewStateRef = useRef(viewState);
  viewStateRef.current = viewState;
  const onViewStateChangeRef = useRef(onViewStateChange);
  onViewStateChangeRef.current = onViewStateChange;
  const onFocusHandledRef = useRef(onFocusHandled);
  onFocusHandledRef.current = onFocusHandled;

  const [webglError, setWebglError] = useState(false);
  const [contextEpoch, setContextEpoch] = useState(0);
  const [scale, setScale] = useState(1);
  const [hoveredId, setHoveredId] = useState("");
  const [hoverRackId, setHoverRackId] = useState("");
  const [hoverTip, setHoverTip] = useState<HoverTip>();

  const { preset, cableMode, showReserve, showEnclosure } = viewState;

  const model = useMemo(
    () => buildRackScene(inputs, result, issueTargets),
    [inputs, result, issueTargets],
  );
  const modelRef = useRef(model);
  modelRef.current = model;

  const selectedSpecificId =
    resolved.kind === "device" ? resolved.device.id : resolved.kind === "pdu" ? resolved.pduId : "";

  const clearHover = useCallback(() => {
    if (hoverRaf.current !== undefined) {
      cancelAnimationFrame(hoverRaf.current);
      hoverRaf.current = undefined;
    }
    setHoveredId("");
    setHoverRackId("");
    setHoverTip(undefined);
  }, []);

  const resolvedRef = useRef(resolved);
  resolvedRef.current = resolved;
  const hoverRackRef = useRef(hoverRackId);
  hoverRackRef.current = hoverRackId;

  const syncOverlayPositions = useCallback(() => {
    const engine = engineRef.current;
    if (!engine) return;
    const currentModel = modelRef.current;
    const [, dy, dz] = engine.viewOffset();
    const overhead = Math.abs(dz) > Math.abs(dy) * 3.2;

    if (aisleBadgeRef.current) {
      const rear = !overhead && dy > 0.05;
      aisleBadgeRef.current.dataset.aisle = overhead ? "top" : rear ? "hot" : "cold";
      aisleBadgeRef.current.textContent = overhead
        ? t("俯视 · 列间桥架走线")
        : rear
          ? t("热通道 · 背面配电与走线")
          : t("冷通道 · 正面进风");
    }

    const activeRackId = resolvedRef.current.rack.id;
    const hoveredRack = hoverRackRef.current;
    const total = currentModel.racks.length;

    const candidates = currentModel.racks.map((rack, index) => {
      const anchor = overhead ? rack.frontLabelAnchor : rack.labelAnchor;
      const pos = engine.project(anchor);
      const priority =
        rack.id === activeRackId
          ? 4
          : rack.id === hoveredRack
            ? 3
            : rack.hasIssue
              ? 2
              : index === 0 || index === total - 1
                ? 1
                : 0;
      const el = badgeRefs.current.get(rack.id);
      const cacheKey = `${rack.id}:${rack.role}:${el?.textContent ?? ""}`;
      let measured = badgeWidthCache.current.get(cacheKey);
      if (!measured && el) {
        const prevDisplay = el.style.display;
        if (prevDisplay === "none") el.style.display = "inline-flex";
        const w = el.offsetWidth;
        if (prevDisplay === "none") el.style.display = prevDisplay;
        if (w > 0) {
          measured = w;
          badgeWidthCache.current.set(cacheKey, w);
        }
      }
      const halfW = Math.ceil((measured ?? (rack.role === "head" ? 72 : 38)) / 2);
      return { rack, pos, priority, halfW };
    });

    const sorted = [...candidates].sort((a, b) => b.priority - a.priority);
    const placed: { l: number; r: number; t: number; b: number }[] = [];
    const pillH = 20;

    for (const item of sorted) {
      const el = badgeRefs.current.get(item.rack.id);
      if (!el) continue;
      if (!item.pos.visible) {
        el.style.display = "none";
        continue;
      }
      const x = Math.round(item.pos.x);
      const y = Math.round(item.pos.y);
      const multiTier = total <= 4 || item.priority >= 2;
      const tryOffsets = overhead
        ? multiTier
          ? [0, 24, 48]
          : [0]
        : multiTier
          ? [0, -32, -62]
          : [0];
      let chosenBox: { l: number; r: number; t: number; b: number } | undefined;
      let chosenY = y;
      for (const dyOffset of tryOffsets) {
        const candY = y + dyOffset;
        if (!overhead && candY < 22 && item.priority < 4) continue;
        const box = overhead
          ? { l: x - item.halfW, r: x + item.halfW, t: candY, b: candY + pillH }
          : { l: x - item.halfW, r: x + item.halfW, t: candY - pillH, b: candY };
        const collides =
          item.priority < 4 &&
          placed.some(
            (other) =>
              !(
                box.r + 3 < other.l ||
                box.l - 3 > other.r ||
                box.b + 2 < other.t ||
                box.t - 2 > other.b
              ),
          );
        if (!collides) {
          chosenBox = box;
          chosenY = candY;
          break;
        }
      }
      if (!chosenBox) {
        el.style.display = "none";
      } else {
        placed.push(chosenBox);
        el.style.display = "inline-flex";
        el.style.transform = overhead
          ? `translate(${x}px, ${chosenY}px) translate(-50%, 0%)`
          : `translate(${x}px, ${chosenY}px) translate(-50%, -100%)`;
      }
    }
  }, []);

  useEffect(() => {
    if (!canvas) return;
    const onLost = (e: Event) => {
      e.preventDefault();
      engineRef.current?.cancelPendingFrames();
      clearHover();
      setWebglError(true);
    };
    const onRestored = () => {
      setWebglError(false);
      setContextEpoch((n) => n + 1);
    };
    canvas.addEventListener("webglcontextlost", onLost);
    canvas.addEventListener("webglcontextrestored", onRestored);
    return () => {
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
    };
  }, [canvas, clearHover]);

  useLayoutEffect(() => {
    if (!canvas) return;
    let instance: RackSceneEngine;
    try {
      instance = new RackSceneEngine(
        canvas,
        syncOverlayPositions,
        setScale,
        () => {
          if (viewStateRef.current.preset !== undefined) {
            onViewStateChangeRef.current({ preset: undefined });
          }
        },
        clearHover,
      );
      instance.setInitialPose(viewStateRef.current.cameraPose);
      setWebglError(false);
    } catch {
      setWebglError(true);
      return;
    }
    engineRef.current = instance;
    return () => {
      onViewStateChangeRef.current({ cameraPose: instance.capturePose() });
      instance.dispose();
      engineRef.current = null;
    };
  }, [canvas, contextEpoch, syncOverlayPositions, clearHover]);

  useLayoutEffect(() => {
    if (!webglError) engineRef.current?.resize(size.width, size.height);
  }, [canvas, contextEpoch, webglError, size.width, size.height]);

  useLayoutEffect(() => {
    if (!webglError) engineRef.current?.load(model);
  }, [canvas, contextEpoch, webglError, model]);

  useLayoutEffect(() => {
    if (!webglError) engineRef.current?.setLayers({ showReserve, showEnclosure, cableMode });
  }, [canvas, contextEpoch, webglError, model, showReserve, showEnclosure, cableMode]);

  useLayoutEffect(() => {
    if (webglError) return;
    engineRef.current?.setHighlight(
      resolved.rack.id,
      selectedSpecificId,
      hoveredId,
      resolved.linkedIds,
    );
    syncOverlayPositions();
  }, [
    canvas,
    contextEpoch,
    webglError,
    model,
    resolved.rack.id,
    selectedSpecificId,
    hoveredId,
    resolved.linkedIds,
    syncOverlayPositions,
  ]);

  useLayoutEffect(() => {
    if (
      webglError ||
      !focusRequest ||
      focusRequest.token === handledFocusToken.current ||
      !engineRef.current ||
      !size.width ||
      !size.height
    )
      return;
    handledFocusToken.current = focusRequest.token;
    const switchedPreset = engineRef.current.focusId(focusRequest.targetId);
    onViewStateChangeRef.current({ preset: switchedPreset });
    onFocusHandledRef.current?.(focusRequest.token);
  }, [focusRequest, size.width, size.height, model, contextEpoch, webglError]);

  useEffect(() => {
    const stopAll = () => {
      engineRef.current?.stopKeys();
      clearHover();
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") stopAll();
    };
    window.addEventListener("blur", stopAll);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("blur", stopAll);
      document.removeEventListener("visibilitychange", onVisibility);
      if (hoverRaf.current !== undefined) cancelAnimationFrame(hoverRaf.current);
    };
  }, [clearHover]);

  const describeHit = (hit: PickMeta): { head: string; meta: string } => {
    if (hit.kind === "device" && hit.deviceId) {
      const rack = result.racks.find((r) => r.id === hit.rackId);
      const dev = rack?.devices.find((d) => d.id === hit.deviceId);
      if (dev) {
        const range = dev.height > 1 ? `U${dev.u}–U${dev.u + dev.height - 1}` : `U${dev.u}`;
        return {
          head: dev.id + " · " + t(kindLabels[dev.kind]),
          meta: hit.rackId + " / " + range + " · " + dev.watts + " W",
        };
      }
    }
    if (hit.kind === "pdu" && hit.deviceId) {
      const parsed = parsePduId(hit.deviceId);
      const rack = result.racks.find((r) => r.id === hit.rackId);
      if (parsed && rack) {
        const watts = rack.feedWatts[parsed.feedIndex] ?? 0;
        const outlets = rack.outlets[parsed.feedIndex] ?? 0;
        return {
          head: hit.deviceId,
          meta:
            (watts / 1000).toFixed(2) +
            " kW · " +
            t("{used} / {total} 个插位", {
              used: outlets,
              total: inputs.pduOutlets,
            }),
        };
      }
    }
    const rack = result.racks.find((r) => r.id === hit.rackId);
    const roleLabel =
      inputs.topology === "row" && result.racks[0]?.id === hit.rackId ? t("列头柜") : t("设备柜");
    return {
      head: hit.rackId + " · " + roleLabel,
      meta: rack
        ? t("占用 {used} / {total} U", { used: rack.usedU, total: inputs.rackUnits }) +
          " · " +
          (rack.watts / 1000).toFixed(2) +
          " kW"
        : roleLabel,
    };
  };

  const applyPreset = (next: CameraPreset) => {
    onViewStateChange({ preset: next });
    engineRef.current?.fitPreset(next);
    canvas?.focus({ preventScroll: true });
  };

  const focusSelection = () => {
    const targetId = selectedSpecificId || resolved.rack.id;
    const switchedPreset = engineRef.current?.focusId(targetId);
    onViewStateChange({ preset: switchedPreset });
    canvas?.focus({ preventScroll: true });
  };

  const fitAll = () => {
    engineRef.current?.fitPreset(preset);
    canvas?.focus({ preventScroll: true });
  };

  const [canvasKey, setCanvasKey] = useState(0);
  const retryWebgl = () => {
    setCanvasKey((n) => n + 1);
  };

  return (
    <div className="rp-scene-panel">
      {!webglError && (
        <div className="rp-scene-toolbar" role="toolbar" aria-label={t("三维场景控制")}>
          <div className="rp-scene-row">
            <div className="rp-scene-presets" role="group" aria-label={t("预设机位")}>
              {(["iso", "front", "rear", "top"] as const).map((id) => (
                <button
                  key={id}
                  type="button"
                  className="rp-chip"
                  aria-pressed={preset === id}
                  onClick={() => applyPreset(id)}
                >
                  {t(presetLabels[id])}
                </button>
              ))}
            </div>
            <div className="rp-scene-quick">
              <button
                type="button"
                className="rp-icon-btn rp-scene-icon-btn"
                aria-label={t("聚焦当前选中对象（F）")}
                title={t("聚焦当前选中对象（F）")}
                onClick={focusSelection}
              >
                <Icon name="locate" size={13} />
              </button>
              <button
                type="button"
                className="rp-icon-btn rp-scene-icon-btn"
                aria-label={t("适应全部机柜（Home）")}
                title={t("适应全部机柜（Home）")}
                onClick={fitAll}
              >
                <Icon name="fit" size={13} />
              </button>
            </div>
          </div>
          <div className="rp-scene-row">
            <div className="rp-scene-layers">
              <span className="rp-select-box rp-select-compact">
                <select
                  aria-label={t("线缆显示层级")}
                  value={cableMode}
                  onChange={(e) =>
                    onViewStateChange({ cableMode: e.target.value as CableLayerMode })
                  }
                >
                  <option value="all">{t("全部线缆")}</option>
                  <option value="linked">{t("仅选中关联")}</option>
                  <option value="network">{t("业务与管理网")}</option>
                  <option value="power">{t("配电回路")}</option>
                  <option value="none">{t("隐藏线缆")}</option>
                </select>
                <Icon name="chevron-down" size={12} />
              </span>
              {inputs.reservePct > 0 && (
                <button
                  type="button"
                  className="rp-chip"
                  aria-pressed={showReserve}
                  onClick={() => onViewStateChange({ showReserve: !showReserve })}
                >
                  {t("预留空间")}
                </button>
              )}
              <button
                type="button"
                className="rp-chip"
                aria-pressed={showEnclosure}
                onClick={() => onViewStateChange({ showEnclosure: !showEnclosure })}
              >
                {t("侧板包络")}
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="rp-scene-stage">
        <canvas
          key={canvasKey}
          ref={setCanvas}
          className="rp-scene-canvas"
          tabIndex={webglError ? -1 : 0}
          aria-hidden={webglError || undefined}
          style={webglError ? { visibility: "hidden", pointerEvents: "none" } : undefined}
          aria-label={t("机柜三维场景")}
          aria-keyshortcuts="W A S D Q E ArrowUp ArrowDown ArrowLeft ArrowRight F Home Escape"
          onContextMenu={(e) => e.preventDefault()}
          onBlur={() => {
            engineRef.current?.stopKeys();
            clearHover();
          }}
          onPointerDown={(e) => {
            e.currentTarget.focus({ preventScroll: true });
            dragState.current = { x: e.clientX, y: e.clientY, moved: 0 };
            clearHover();
          }}
          onPointerMove={(e) => {
            const drag = dragState.current;
            if (drag && e.buttons) {
              const step = Math.hypot(e.clientX - drag.x, e.clientY - drag.y);
              dragState.current = { x: e.clientX, y: e.clientY, moved: drag.moved + step };
              return;
            }
            if (e.buttons || e.pointerType === "touch") return;
            const rect = e.currentTarget.getBoundingClientRect();
            const x = e.clientX - rect.left;
            const y = e.clientY - rect.top;
            if (hoverRaf.current !== undefined) cancelAnimationFrame(hoverRaf.current);
            hoverRaf.current = requestAnimationFrame(() => {
              hoverRaf.current = undefined;
              const hit = engineRef.current?.pick(x, y);
              if (!hit) {
                setHoveredId("");
                setHoverRackId("");
                setHoverTip(undefined);
                return;
              }
              setHoveredId(hit.pickId);
              setHoverRackId(hit.rackId);
              const info = describeHit(hit);
              setHoverTip({
                x: Math.min(Math.max(10, x + 14), Math.max(10, rect.width - 220)),
                y: Math.min(Math.max(10, y + 14), Math.max(10, rect.height - 64)),
                ...info,
              });
            });
          }}
          onPointerUp={(e) => {
            const drag = dragState.current;
            dragState.current = undefined;
            if (!drag || e.button !== 0 || drag.moved > 5) return;
            const rect = e.currentTarget.getBoundingClientRect();
            const hit = engineRef.current?.pick(e.clientX - rect.left, e.clientY - rect.top);
            if (hit) {
              onSelect({ rack: hit.rackId, device: hit.deviceId });
            } else {
              onSelect({ rack: resolved.rack.id });
            }
          }}
          onDoubleClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const hit = engineRef.current?.pick(e.clientX - rect.left, e.clientY - rect.top);
            if (hit) {
              onSelect({ rack: hit.rackId, device: hit.deviceId });
              const switched = engineRef.current?.focusId(hit.pickId);
              onViewStateChange({ preset: switched });
            }
          }}
          onPointerLeave={clearHover}
          onKeyDown={(e) => {
            if (e.metaKey || e.ctrlKey || e.altKey) {
              engineRef.current?.stopKeys();
              return;
            }
            if (e.key === "f" || e.key === "F") {
              e.preventDefault();
              focusSelection();
              return;
            }
            if (e.key === "Home") {
              e.preventDefault();
              fitAll();
              return;
            }
            if (e.key === "Escape" && selectedSpecificId) {
              e.preventDefault();
              onSelect({ rack: resolved.rack.id });
              return;
            }
            if (engineRef.current?.handleKey(e.code, true)) {
              e.preventDefault();
            }
          }}
          onKeyUp={(e) => {
            if (e.key === "Meta" || e.key === "Control" || e.key === "Alt") {
              engineRef.current?.stopKeys();
              return;
            }
            if (engineRef.current?.handleKey(e.code, false)) {
              e.preventDefault();
            }
          }}
        />

        {webglError ? (
          <div className="rp-scene-fallback" role="alert">
            <Icon name="cube" size={24} />
            <h3>{t("当前环境无法启动 WebGL 三维视图")}</h3>
            <p>{t("请检查图形加速配置，或切回二维机柜立面继续编辑与校核。")}</p>
            <div className="rp-fallback-actions">
              <button type="button" className="rp-secondary" onClick={retryWebgl}>
                {t("重新加载三维视图")}
              </button>
              <button type="button" className="rp-primary" onClick={onSwitchTo2D}>
                {t("切回机柜立面")}
              </button>
            </div>
          </div>
        ) : (
          <>
            <div className="rp-scene-overlay">
              <span ref={aisleBadgeRef} className="rp-aisle-tag" data-aisle="cold">
                {t("冷通道 · 正面进风")}
              </span>
              {model.racks.map((rack) => {
                const activeRack = resolved.rack.id === rack.id && resolved.kind === "rack";
                const containsSelected = resolved.rack.id === rack.id && resolved.kind !== "rack";
                return (
                  <button
                    key={rack.id}
                    ref={(node) => {
                      if (node) badgeRefs.current.set(rack.id, node);
                      else badgeRefs.current.delete(rack.id);
                    }}
                    type="button"
                    className="rp-scene-rack-tag"
                    data-scene-rack={rack.id}
                    data-active={activeRack || undefined}
                    data-contains={containsSelected || undefined}
                    data-issue={rack.hasIssue || undefined}
                    onClick={() => {
                      onSelect({ rack: rack.id });
                      const switched = engineRef.current?.focusId(rack.id);
                      onViewStateChange({ preset: switched });
                    }}
                  >
                    <span>{rack.id}</span>
                    {rack.role === "head" && <small>{t("列头柜")}</small>}
                  </button>
                );
              })}
            </div>

            {hoverTip && (
              <div
                className="rp-scene-tooltip"
                style={{ left: hoverTip.x, top: hoverTip.y }}
                role="tooltip"
              >
                <strong>{hoverTip.head}</strong>
                <small>{hoverTip.meta}</small>
              </div>
            )}

            <div className="rp-scene-hud-bottom">
              <div className="rp-scene-zoom">
                <Icon name="search-plus" size={14} />
                <input
                  type="range"
                  min={Math.log2(MIN_ZOOM)}
                  max={Math.log2(MAX_ZOOM)}
                  step="any"
                  value={Math.max(
                    Math.log2(MIN_ZOOM),
                    Math.min(Math.log2(MAX_ZOOM), Math.log2(scale)),
                  )}
                  aria-label={t("三维缩放")}
                  aria-valuetext={`${Math.round(scale * 100)}%`}
                  onChange={(e) => engineRef.current?.setZoom(2 ** e.currentTarget.valueAsNumber)}
                />
              </div>
              <span
                className="rp-scene-hint"
                title={t(
                  "左键旋转 · 右键平移 · 滚轮缩放 · WASD/QE 漫游 · 方向键转向 · F 聚焦 · Home 全景",
                )}
              >
                {t("拖拽旋转/平移 · 滚轮缩放 · WASD/QE 漫游 · F 聚焦")}
              </span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

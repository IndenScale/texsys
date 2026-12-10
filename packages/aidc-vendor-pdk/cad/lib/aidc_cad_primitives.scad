// Parametric Mechanical CAD Primitives (millimeters, +Z up, -Y front, Manifold-safe)
// Copyright (c) TexSys AIDC Hardware PDK

module box_at(x0, y0, z0, sx, sy, sz) {
  translate([x0, y0, z0]) cube([sx, sy, sz]);
}

// Fast chamfered box using an octagon/beveled hull of 2D/3D boxes (Manifold-watertight, zero slow minkowski)
module chamfer_box(x0, y0, z0, sx, sy, sz, c = 8) {
  cc = min(c, sx * 0.2, sy * 0.2, sz * 0.2);
  if (cc <= 0.2) {
    translate([x0, y0, z0]) cube([sx, sy, sz]);
  } else {
    translate([x0, y0, z0]) hull() {
      translate([cc, cc, 0]) cube([sx - 2 * cc, sy - 2 * cc, sz]);
      translate([cc, 0, cc]) cube([sx - 2 * cc, sy, sz - 2 * cc]);
      translate([0, cc, cc]) cube([sx, sy - 2 * cc, sz - 2 * cc]);
    }
  }
}

// Corrugated ISO shipping-container wall along X (thickness along Y at y0, height sz)
module corrugated_wall_x(x0, y0, z0, length_x, thick_y, height_z, pitch = 220, rib_depth = 16) {
  n = max(1, floor(length_x / pitch));
  step = length_x / n;
  translate([x0, y0, z0]) union() {
    cube([length_x, max(4, thick_y - rib_depth), height_z]);
    for (i = [0 : n - 1]) {
      translate([i * step + step * 0.16, thick_y - rib_depth, 0])
        chamfer_box(0, 0, 0, step * 0.56, rib_depth, height_z, c = 6);
    }
  }
}

// Angled louver bank on front/side panel (panel lies in X-Z plane at y0..y0+sy)
module louver_bank_x(x0, y0, z0, sx, sy, sz, blade_count = 8) {
  pitch = sz / max(2, blade_count);
  translate([x0, y0, z0]) union() {
    // Perimeter trim frame
    cube([sx, sy, max(4, pitch * 0.22)]);
    translate([0, 0, sz - max(4, pitch * 0.22)]) cube([sx, sy, max(4, pitch * 0.22)]);
    cube([max(4, sx * 0.03), sy, sz]);
    translate([sx - max(4, sx * 0.03), 0, 0]) cube([max(4, sx * 0.03), sy, sz]);
    for (i = [0 : blade_count - 1]) {
      translate([0, sy * 0.15, i * pitch + pitch * 0.35])
        cube([sx, sy * 0.72, max(3, pitch * 0.42)]);
    }
  }
}

// Industrial bolted ANSI pipe flange centered at (cx, cy, cz), axis = "Z" | "Y" | "X"
module ansi_flange(cx, cy, cz, od, bore, thick = 22, bolts = 8, axis = "Z") {
  translate([cx, cy, cz])
  rotate(axis == "Y" ? [90, 0, 0] : (axis == "X" ? [0, 90, 0] : [0, 0, 0]))
  difference() {
    union() {
      cylinder(h = thick, d = od, center = true, $fn = 24);
      for (b = [0 : bolts - 1]) {
        ang = b * (360 / bolts);
        rotate([0, 0, ang])
          translate([od * 0.41, 0, 0])
            cylinder(h = thick + 10, d = max(8, od * 0.065), center = true, $fn = 6);
      }
    }
    if (bore > 4)
      cylinder(h = thick + 16, d = bore, center = true, $fn = 16);
  }
}

// Wafer butterfly valve body + manual gear operator / handwheel
module butterfly_valve(cx, cy, cz, pipe_od, axis = "Z") {
  translate([cx, cy, cz])
  rotate(axis == "Y" ? [90, 0, 0] : (axis == "X" ? [0, 90, 0] : [0, 0, 0]))
  union() {
    cylinder(h = max(36, pipe_od * 0.34), d = pipe_od * 1.32, center = true, $fn = 20);
    // Stem neck & gearbox
    translate([pipe_od * 0.65, 0, 0])
      cube([pipe_od * 0.65, max(24, pipe_od * 0.25), max(28, pipe_od * 0.25)], center = true);
    translate([pipe_od * 0.98, 0, 0])
      rotate([0, 90, 0])
        cylinder(h = 16, d = pipe_od * 1.15, center = true, $fn = 18);
  }
}

// Machined UQD/BMQC dripless liquid-cooling quick-disconnect coupling protruding in +Y or -Y
module uqd_coupling(cx, cy, cz, od = 22, len = 46, dir = 1) {
  translate([cx, cy + dir * (len * 0.5), cz])
  rotate([90, 0, 0])
  union() {
    cylinder(h = len, d = od * 0.72, center = true, $fn = 16);
    translate([0, 0, dir * (-len * 0.15)])
      cylinder(h = len * 0.36, d = od, center = true, $fn = 8);
    translate([0, 0, dir * (len * 0.25)])
      cylinder(h = len * 0.24, d = od * 0.88, center = true, $fn = 16);
  }
}

// Spun axial condenser fan shroud + concentric rings + central hub + 5 pitched blades
module axial_fan_shroud(cx, cy, cz, outer_d, height) {
  translate([cx, cy, cz])
  difference() {
    cylinder(h = height, d1 = outer_d, d2 = outer_d * 0.95, $fn = 24);
    translate([0, 0, -2])
      cylinder(h = height + 4, d = outer_d * 0.86, $fn = 24);
  }
}

module axial_fan_rotor_and_guard(cx, cy, cz, outer_d, height) {
  inner_d = outer_d * 0.84;
  translate([cx, cy, cz]) union() {
    // Central motor hub
    translate([0, 0, height * 0.28])
      cylinder(h = height * 0.42, d = inner_d * 0.28, $fn = 16);
    // 5 twisted fan blades
    for (b = [0 : 4]) {
      rotate([0, 0, b * 72])
        translate([inner_d * 0.24, 0, height * 0.48])
          rotate([26, 0, 0])
            cube([inner_d * 0.36, max(12, inner_d * 0.13), 8], center = true);
    }
    // Wire finger-guard struts + concentric guard ring at top
    translate([0, 0, height * 0.94]) union() {
      difference() {
        cylinder(h = 6, d = inner_d * 0.62, $fn = 18);
        translate([0, 0, -1]) cylinder(h = 8, d = inner_d * 0.56, $fn = 18);
      }
      for (s = [0 : 3]) {
        rotate([0, 0, s * 45])
          cube([inner_d * 0.96, 5, 6], center = true);
      }
    }
  }
}

// Structural H-beam column/girder centered in X-Y at (cx, cy, z0..z0+h)
module h_beam_z(cx, cy, z0, w, d, h, tf = 16, tw = 12) {
  translate([cx, cy, z0]) union() {
    translate([-w * 0.5, -d * 0.5, 0]) cube([w, tf, h]);
    translate([-w * 0.5, d * 0.5 - tf, 0]) cube([w, tf, h]);
    translate([-tw * 0.5, -d * 0.5 + tf * 0.5, 0]) cube([tw, d - tf, h]);
  }
}

// Truck tandem wheel + tire (rolling axis along Y, centered at (cx, cy, cz))
module truck_wheel(cx, cy, cz, tire_od = 1040, width = 280) {
  translate([cx, cy, cz])
  rotate([90, 0, 0])
  difference() {
    cylinder(h = width, d = tire_od, center = true, $fn = 24);
    cylinder(h = width + 4, d = tire_od * 0.54, center = true, $fn = 18);
  }
}

module truck_rim(cx, cy, cz, tire_od = 1040, width = 260) {
  translate([cx, cy, cz])
  rotate([90, 0, 0])
  union() {
    cylinder(h = width * 0.72, d = tire_od * 0.55, center = true, $fn = 18);
    cylinder(h = width * 0.92, d = tire_od * 0.24, center = true, $fn = 12);
  }
}

// Hot-swap 2.5" NVMe drive caddy front face (with micro latch & handle)
module nvme_caddy(x0, y0, z0, w = 18, h = 76) {
  translate([x0, y0, z0]) union() {
    chamfer_box(0, 0, 0, w, 14, h, c = 1.5);
    // Magenta/red eject latch accent
    translate([2, -3, h * 0.18]) cube([w - 4, 4, 10]);
  }
}

// Individual OSFP 800G port cage + pull-tab bay
module osfp_cage(x0, y0, z0, w = 11.2, h = 15.0) {
  translate([x0, y0, z0]) union() {
    cube([w, 12, h]);
    translate([1.4, -2.5, 2.0]) cube([w - 2.8, 3, h - 4.0]);
  }
}

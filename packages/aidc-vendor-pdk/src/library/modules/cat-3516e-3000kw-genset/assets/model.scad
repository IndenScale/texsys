// Caterpillar C175 / 3516E 3.0 MW Containerized Standby Generator (12192 x 2438 x 3950 mm)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

L = 12192;
D = 2438;
H = 3950;
BOX_H = 2900;

module cat_3516e_part(part = "all") {
  if (part == "all" || part == "chassis") {
    // Double-wall sub-base belly fuel tank (0..620 mm) with corner twist-lock pockets & fuel fill cap
    chamfer_box(0, 0, 0, L, D, 620, c = 12);
    // Exhaust muffler mounting saddle cradles on container roof
    for (sx = [3200, 6800]) {
      chamfer_box(sx, 260, BOX_H, 260, D - 520, 240, c = 8);
    }
  }

  if (part == "all" || part == "yellow_cat") {
    // 40ft High-Cube Corrugated ISO Acoustic Enclosure (Z=620..2900)
    // Lower/upper perimeter frame rails + corner posts
    chamfer_box(0, 0, 620, L, D, 120, c = 8);
    chamfer_box(0, 0, BOX_H - 120, L, D, 120, c = 8);
    for (cx = [0, L - 180]) {
      for (cy = [0, D - 180]) {
        chamfer_box(cx, cy, 720, 180, 180, BOX_H - 820, c = 8);
      }
    }
    // Roof top deck & rear/end plates
    chamfer_box(60, 60, BOX_H - 90, L - 120, D - 120, 90, c = 6);
    box_at(60, 80, 720, L - 120, D - 160, BOX_H - 820);
    // True corrugated container ribs along both -Y (outward) and +Y sides!
    n_ribs = max(1, floor((L - 400) / 240));
    step_r = (L - 400) / n_ribs;
    for (ri = [0 : n_ribs - 1]) {
      translate([200 + ri * step_r + step_r * 0.16, 42, 740])
        chamfer_box(0, 0, 0, step_r * 0.56, 26, BOX_H - 860, c = 6);
    }
    corrugated_wall_x(200, D - 70, 740, L - 400, 48, BOX_H - 860, pitch = 240, rib_depth = 20);
  }

  if (part == "all" || part == "dark_grille") {
    // 4 Recessed Acoustic Intake Louver Bays on -Y & +Y walls + Front Radiator Discharge Grille
    for (li = [0 : 3]) {
      lx = 820 + li * 2550;
      louver_bank_x(lx, -8, 1020, 1520, 70, 1480, blade_count = 12);
      louver_bank_x(lx, D - 62, 1020, 1520, 70, 1480, blade_count = 12);
    }
    // Front (+X) radiator discharge grille
    translate([L - 65, 220, 820]) cube([75, D - 440, BOX_H - 960]);
    // Exhaust pipe bore tips
    for (ey = [D * 0.34, D * 0.66]) {
      translate([2180, ey, 3510]) cylinder(h = 440, d = 320, $fn = 18);
    }
  }

  if (part == "all" || part == "stainless") {
    // Twin roof-mounted cylindrical critical-grade exhaust silencers + risers + angled rain elbows
    for (ey = [D * 0.34, D * 0.66]) {
      translate([2500, ey, 3440]) rotate([0, 90, 0]) cylinder(h = 5400, d = 740, $fn = 24);
      ansi_flange(2540, ey, 3440, 820, 0, thick = 40, bolts = 12, axis = "X");
      ansi_flange(7860, ey, 3440, 820, 0, thick = 40, bolts = 12, axis = "X");
      // Vertical riser elbow from roof deck up into muffler
      translate([7400, ey, BOX_H]) cylinder(h = 560, d = 380, $fn = 18);
      // Tailpipe exit stack rising to 3950mm
      translate([2180, ey, 3440]) cylinder(h = 510, d = 380, $fn = 18);
    }
    // Cam-lock door bars & corner ISO twist-lock castings
    for (cx = [0, L - 160]) {
      for (cy = [0, D - 160]) {
        box_at(cx, cy, BOX_H - 120, 160, 160, 120);
        box_at(cx, cy, 0, 160, 160, 120);
      }
    }
    for (bx = [1200, 3800, 6400, 9000]) {
      box_at(bx, -26, 980, 32, 32, 1380);
    }
  }
}

cat_3516e_part(PART);

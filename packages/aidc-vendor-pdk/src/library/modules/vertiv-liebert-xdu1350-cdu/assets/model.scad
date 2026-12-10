// Vertiv Liebert XDU1350 Coolant Distribution Unit (900 x 1243 x 2069 mm | 1.35 MW)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

W = 900;
D = 1243;
H = 2069;

module vertiv_xdu_part(part = "all") {
  if (part == "all" || part == "chassis") {
    chamfer_box(0, 0, 0, W, D, 110, c = 6);
    chamfer_box(0, 25, 110, W, D - 25, H - 410, c = 8);
    chamfer_box(0, 0, H - 300, W, D, 300, c = 8);
    // Double front service doors with vertical center reveal
    chamfer_box(24, -10, 140, 418, 42, H - 920, c = 5);
    chamfer_box(458, -10, 140, 418, 42, H - 920, c = 5);
    // Upper control compartment door
    chamfer_box(24, -10, H - 750, W - 48, 42, 430, c = 5);
  }

  if (part == "all" || part == "dark_grille") {
    louver_bank_x(65, -16, 220, 336, 24, 520, blade_count = 8);
    louver_bank_x(499, -16, 220, 336, 24, 520, blade_count = 8);
  }

  if (part == "all" || part == "stainless") {
    // Rotary disconnect handle + door T-handles + analog pressure gauges + manifold clamps
    box_at(388, -28, 760, 24, 24, 180);
    box_at(488, -28, 760, 24, 24, 180);
    // Rotary breaker switch on upper right
    translate([760, -28, H - 560]) cylinder(h = 44, d = 68, $fn = 6);
    // Top pressure gauges
    for (gx = [220, 680]) {
      translate([gx, 460, H + 65]) rotate([90, 0, 0]) cylinder(h = 28, d = 76, $fn = 18);
    }
    for (fx = [60, W - 60]) {
      for (fy = [60, D - 60]) {
        translate([fx, fy, 0]) cylinder(h = 20, d = 56, $fn = 16);
      }
    }
  }

  if (part == "all" || part == "orange_hv") {
    // Red/Orange E-stop mushroom pushbutton collar
    translate([640, -26, H - 560]) rotate([90, 0, 0]) cylinder(h = 34, d = 56, center = true, $fn = 16);
  }

  if (part == "all" || part == "glass_hmi") {
    // Vertiv Liebert iCOM 9" glass HMI screen
    chamfer_box(220, -18, H - 670, 340, 20, 240, c = 4);
  }

  if (part == "all" || part == "blue_coolant") {
    // Top DN150 Primary & Secondary Supply Piping + ANSI Flanges + Butterfly Valves
    for (py = [420, 860]) {
      translate([240, py, H - 10]) cylinder(h = 240, d = 168, $fn = 18);
      ansi_flange(240, py, H + 215, 280, 130, thick = 26, bolts = 8, axis = "Z");
      butterfly_valve(240, py, H + 115, pipe_od = 168, axis = "Z");
    }
  }

  if (part == "all" || part == "red_coolant") {
    // Top DN150 Primary & Secondary Return Piping + ANSI Flanges + Butterfly Valves
    for (py = [420, 860]) {
      translate([660, py, H - 10]) cylinder(h = 240, d = 168, $fn = 18);
      ansi_flange(660, py, H + 215, 280, 130, thick = 26, bolts = 8, axis = "Z");
      butterfly_valve(660, py, H + 115, pipe_od = 168, axis = "Z");
    }
  }
}

vertiv_xdu_part(PART);

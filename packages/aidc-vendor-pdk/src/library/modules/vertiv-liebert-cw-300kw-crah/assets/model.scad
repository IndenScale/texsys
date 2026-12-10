// Vertiv Liebert CW 300 kW Downflow Air Handler / CRAH (2960 x 1120 x 2540 mm)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

W = 2960;
D = 1120;
H = 2540;

module vertiv_cw_part(part = "all") {
  if (part == "all" || part == "chassis") {
    chamfer_box(0, 0, 0, W, D, 110, c = 8);
    chamfer_box(0, 30, 110, W, D - 30, H - 520, c = 10);
    // 3 Beveled Front Service Doors with crisp reveal gaps
    bay_w = (W - 100) / 3;
    for (bi = [0 : 2]) {
      chamfer_box(40 + bi * (bay_w + 10), -10, 160, bay_w, 46, H - 590, c = 6);
    }
  }

  if (part == "all" || part == "white_coat") {
    // Top acoustic airfoil discharge plenum with vertical seam lines
    chamfer_box(0, 0, H - 410, W, D, 410, c = 10);
  }

  if (part == "all" || part == "dark_grille") {
    // Lower intake acoustic louvers + top discharge airflow dampers
    louver_bank_x(160, -14, 240, W - 320, 26, 460, blade_count = 7);
    louver_bank_x(160, D - 20, H - 360, W - 320, 30, 300, blade_count = 5);
  }

  if (part == "all" || part == "stainless") {
    // Door locking handles & iCOM controller trim frame
    bay_w = (W - 100) / 3;
    for (bi = [0 : 2]) {
      box_at(40 + bi * (bay_w + 10) + bay_w * 0.85, -24, 1180, 28, 22, 190);
    }
  }

  if (part == "all" || part == "trim_blue") {
    chamfer_box(W * 0.5 - 170, -18, 1340, 340, 20, 260, c = 4);
  }

  if (part == "all" || part == "glass_hmi") {
    chamfer_box(W * 0.5 - 140, -24, 1370, 280, 16, 190, c = 2);
  }

  if (part == "all" || part == "blue_coolant") {
    translate([2320, -130, 420]) rotate([90, 0, 0]) cylinder(h = 280, d = 168, center = true, $fn = 18);
    ansi_flange(2320, -265, 420, 280, 130, thick = 26, bolts = 8, axis = "Y");
    butterfly_valve(2320, -170, 420, pipe_od = 168, axis = "Y");
  }

  if (part == "all" || part == "red_coolant") {
    translate([2640, -130, 420]) rotate([90, 0, 0]) cylinder(h = 280, d = 168, center = true, $fn = 18);
    ansi_flange(2640, -265, 420, 280, 130, thick = 26, bolts = 8, axis = "Y");
    butterfly_valve(2640, -170, 420, pipe_od = 168, axis = "Y");
  }
}

vertiv_cw_part(PART);

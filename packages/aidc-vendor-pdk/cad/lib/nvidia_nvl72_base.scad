// Shared NVIDIA MGX NVL72 Liquid-Cooled Rack (GB200: 600x1200x2260 | GB300: 600x1068x2495 mm)
include <aidc_cad_primitives.scad>;

module nvidia_nvl72_part(part = "all", W = 600, D = 1200, H = 2260) {
  FRAME = 32;
  IN_W = W - 2 * FRAME;

  if (part == "all" || part == "chassis") {
    // Main beveled outer rack frame (plinth, top hat, vertical corner mullions, side panels)
    chamfer_box(0, 0, 0, W, D, 95, c = 6);
    chamfer_box(0, 0, H - 85, W, D, 85, c = 6);
    chamfer_box(0, 0, 90, 28, D, H - 170, c = 4);
    chamfer_box(W - 28, 0, 90, 28, D, H - 170, c = 4);
    box_at(12, 35, 92, 16, D - 70, H - 174);
    box_at(W - 28, 35, 92, 16, D - 70, H - 174);

    // Dual Mid-Height ORv3 Power Shelves (8 x 3kW shelf bays)
    chamfer_box(FRAME, 20, 420, IN_W, D - 110, 125, c = 3);
    chamfer_box(FRAME, 20, H - 480, IN_W, D - 110, 125, c = 3);

    // 18 x 1U Compute Trays + 9 x NVLink Switch Trays between shelves
    tray_span = H - 1180;
    tray_step = tray_span / 20;
    for (ti = [0 : 19]) {
      tz = 570 + ti * tray_step;
      chamfer_box(FRAME + 4, 24, tz, IN_W - 8, D - 115, tray_step - 4, c = 2);
    }
  }

  if (part == "all" || part == "dark_grille") {
    // Front recessed perforated bezel trays with individual latch slots
    tray_span = H - 1180;
    tray_step = tray_span / 20;
    for (ti = [0 : 19]) {
      tz = 574 + ti * tray_step;
      louver_bank_x(FRAME + 22, 6, tz, IN_W - 44, 18, max(20, tray_step - 12), blade_count = 3);
    }
    // Bottom & top mesh acoustic intake doors
    louver_bank_x(FRAME + 16, 6, 110, IN_W - 32, 16, 290, blade_count = 10);
    louver_bank_x(FRAME + 16, 6, H - 335, IN_W - 32, 16, 230, blade_count = 8);
  }

  if (part == "all" || part == "trim_green") {
    // Signature sculpted NVIDIA satin green top & lower chamfered fascia bars
    chamfer_box(FRAME + 8, -8, H - 290, IN_W - 16, 24, 185, c = 6);
    chamfer_box(FRAME + 8, -8, 120, IN_W - 16, 24, 195, c = 6);
    // Vertical glowing accent chevrons on left & right mullions
    chamfer_box(12, -4, 340, 12, 10, H - 660, c = 2);
    chamfer_box(W - 24, -4, 340, 12, 10, H - 660, c = 2);
  }

  if (part == "all" || part == "copper") {
    // Rear Central 400A/48V Blind-Mate Copper Busbar Stack
    chamfer_box(W * 0.5 - 24, D - 88, 120, 48, 42, H - 240, c = 3);
    for (bi = [0 : 19]) {
      tz = 582 + bi * ((H - 1180) / 20);
      box_at(W * 0.5 - 16, D - 102, tz, 32, 24, 12);
    }
  }

  if (part == "all" || part == "stainless") {
    // CNC leveling feet + tray pull handles + rear manifold support brackets
    for (fx = [45, W - 45]) {
      for (fy = [55, D - 55]) {
        translate([fx, fy, 0]) cylinder(h = 22, d = 52, $fn = 16);
      }
    }
    for (bi = [0 : 7]) {
      box_at(115, D - 60, 260 + bi * 240, W - 230, 18, 18);
    }
  }

  if (part == "all" || part == "blue_coolant") {
    translate([135, D - 44, 120]) cylinder(h = H - 220, d = 52, $fn = 20);
    for (bi = [0 : 9]) {
      uqd_coupling(135, D - 96, 590 + bi * ((H - 1180) / 10), od = 20, len = 52, dir = 1);
    }
    ansi_flange(135, D - 44, 120, 110, 42, thick = 18, bolts = 6, axis = "Z");
  }

  if (part == "all" || part == "red_coolant") {
    translate([W - 135, D - 44, 120]) cylinder(h = H - 220, d = 52, $fn = 20);
    for (bi = [0 : 9]) {
      uqd_coupling(W - 135, D - 96, 590 + bi * ((H - 1180) / 10), od = 20, len = 52, dir = 1);
    }
    ansi_flange(W - 135, D - 44, 120, 110, 42, thick = 18, bolts = 6, axis = "Z");
  }
}

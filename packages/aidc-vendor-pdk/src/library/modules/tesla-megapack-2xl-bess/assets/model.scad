// Tesla Megapack 2 XL Utility BESS (8800 x 1650 x 2790 mm | 3.9 MWh / 1.927 MW)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

W = 8800;
D = 1650;
H = 2790;

module megapack_part(part = "all") {
  if (part == "all" || part == "concrete") {
    // Chamfered reinforced concrete mounting pad
    chamfer_box(-160, -140, 0, W + 320, D + 280, 140, c = 14);
  }

  if (part == "all" || part == "white_coat") {
    // Core insulated chassis + 4 pairs of beveled front cabinet doors w/ reveal seams
    chamfer_box(20, 40, 140, W - 40, D - 80, H - 520, c = 10);
    bay_w = (W - 220) / 4;
    for (bi = [0 : 3]) {
      bx = 110 + bi * bay_w + 18;
      // Left & right leaf doors per bay so center seam reads sharply in Cycles
      chamfer_box(bx, -8, 220, (bay_w - 36) * 0.48, 56, H - 680, c = 8);
      chamfer_box(bx + (bay_w - 36) * 0.50, -8, 220, (bay_w - 36) * 0.48, 56, H - 680, c = 8);
    }
  }

  if (part == "all" || part == "chassis") {
    // Sculpted overhanging dark top thermal management hood (z=2370..2790) + 4 exhaust cowls
    chamfer_box(60, 20, H - 440, W - 120, D - 40, 320, c = 18);
    for (fi = [0 : 3]) {
      fx = 1150 + fi * 2150;
      chamfer_box(fx - 520, D * 0.5 - 460, H - 140, 1040, 920, 140, c = 10);
    }
    // Lower dark recessed base kickplate trim
    box_at(30, 10, 140, W - 60, D - 20, 75);
  }

  if (part == "all" || part == "dark_grille") {
    // Central inverter radiator bay + lower door air intake louvers + 4 roof exhaust fan blades
    louver_bank_x(3500, -12, 320, 1800, 32, 680, blade_count = 10);
    for (bi = [0 : 3]) {
      bx = 110 + bi * ((W - 220) / 4) + 140;
      louver_bank_x(bx, -14, 280, 620, 22, 320, blade_count = 5);
    }
    for (fi = [0 : 3]) {
      fx = 1150 + fi * 2150;
      louver_bank_x(fx - 420, D * 0.5 - 380, H - 15, 840, 760, 18, blade_count = 9);
    }
  }

  if (part == "all" || part == "stainless") {
    // Vertical lockable T-handles on all 8 cabinet leaves + corner lifting castings
    bay_w = (W - 220) / 4;
    for (bi = [0 : 3]) {
      bx = 110 + bi * bay_w + (bay_w - 36) * 0.45;
      box_at(bx, -26, 980, 24, 26, 260);
      box_at(bx + 70, -26, 980, 24, 26, 260);
    }
    for (cx = [20, W - 140]) {
      for (cy = [30, D - 150]) {
        box_at(cx, cy, H - 460, 120, 120, 65);
      }
    }
  }
}

megapack_part(PART);

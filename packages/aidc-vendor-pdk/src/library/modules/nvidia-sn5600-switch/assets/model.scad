// NVIDIA Spectrum-4 SN5600 51.2 Tbps 64x800G 2U Ethernet Switch (438 x 720 x 88 mm)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

W = 438;
D = 720;
H = 88;
EAR = 16;
BODY_W = W - 2 * EAR;

module sn5600_part(part = "all") {
  if (part == "all" || part == "chassis") {
    chamfer_box(EAR, 6, 0, BODY_W, D - 44, H, c = 3);
    // Molded top airflow stiffener ribs
    for (i = [0 : 4]) {
      box_at(EAR + 34 + i * 74, 65, H - 1.5, 36, 560, 1.5);
    }
    // 4 Rear Hot-Swap Fan Modules & 2 Titanium PSUs
    for (f = [0 : 3]) {
      chamfer_box(EAR + 14 + f * 64, D - 40, 8, 56, 36, H - 16, c = 2);
    }
    for (p = [0 : 1]) {
      chamfer_box(EAR + 282 + p * 56, D - 40, 8, 48, 36, H - 16, c = 2);
    }
  }

  if (part == "all" || part == "dark_grille") {
    // 64 Individual OSFP 800G Port Cages (2 rows x 32 cols across front bezel!)
    // Grouped into 4x8 quads with tiny septum bars for realistic high-density transceiver bay silhouette
    start_x = EAR + 20;
    for (row = [0 : 1]) {
      pz = 14 + row * 24;
      for (col = [0 : 31]) {
        px = start_x + col * 11.4 + floor(col / 8) * 3.0;
        osfp_cage(px, 0, pz, w = 9.4, h = 18.0);
      }
    }
    // Rear fan intake honeycomb grilles
    for (f = [0 : 3]) {
      louver_bank_x(EAR + 18 + f * 64, D - 6, 14, 48, 8, H - 28, blade_count = 4);
    }
  }

  if (part == "all" || part == "trim_green") {
    // Sculpted upper NVIDIA Spectrum-4 green badge strip + RJ45/console bezel trim
    chamfer_box(EAR + 12, -2, H - 22, BODY_W - 24, 10, 14, c = 2);
  }

  if (part == "all" || part == "stainless") {
    // CNC 19" rack ears + thumbscrews + rear hot-swap wire handles
    for (side = [0, 1]) {
      ex = side == 0 ? 0 : W - EAR;
      chamfer_box(ex, 0, 2, EAR + 2, 10, H - 4, c = 1.5);
      hx = side == 0 ? 3 : W - 9;
      box_at(hx, -14, 18, 6, 16, 8);
      box_at(hx, -14, H - 26, 6, 16, 8);
      box_at(hx, -14, 18, 6, 6, H - 36);
    }
    for (f = [0 : 3]) {
      chamfer_box(EAR + 28 + f * 64, D - 6, 36, 28, 16, 16, c = 2);
    }
  }
}

sn5600_part(PART);

// Shared Supermicro 4U 8-GPU Universal DLC Server Chassis (449 x 895 x 174 mm)
include <aidc_cad_primitives.scad>;

module supermicro_4u_part(part = "all") {
  W = 449;
  D = 895;
  H = 174;
  EAR_W = 19;
  BODY_W = W - 2 * EAR_W; // 411 mm rack-width core centered in 449mm ear span

  if (part == "all" || part == "chassis") {
    // Chamfered main server enclosure
    chamfer_box(EAR_W, 10, 0, BODY_W, D - 70, H, c = 5);
    // Front perforated frame cheeks & top lip
    chamfer_box(EAR_W, 0, 0, BODY_W, 14, 16, c = 2);
    chamfer_box(EAR_W, 0, H - 16, BODY_W, 14, 16, c = 2);
    // Molded top & side stamped louver ribs
    for (i = [0 : 5]) {
      box_at(EAR_W + 40 + i * 56, 110, H - 1.5, 28, 620, 1.5);
    }
    // 4 Rear Hot-Swap Titanium PSU Bays (80mm x 140mm)
    for (p = [0 : 3]) {
      px = EAR_W + 24 + p * 68;
      chamfer_box(px, D - 62, 16, 56, 48, 86, c = 3);
    }
    // Top rear cold-plate manifold bulkhead plate
    chamfer_box(EAR_W + 300, D - 62, 14, 96, 46, 142, c = 3);
  }

  if (part == "all" || part == "stainless") {
    // Left & right rack-mount flange ears + CNC pull handles
    for (side = [0, 1]) {
      ex = side == 0 ? 0 : W - EAR_W;
      chamfer_box(ex, 4, 2, EAR_W + 2, 14, H - 4, c = 2);
      // Chrome U-handle protruding at -Y
      hx = side == 0 ? 4 : W - 13;
      box_at(hx, -28, 28, 9, 32, 12);
      box_at(hx, -28, H - 40, 9, 32, 12);
      box_at(hx, -28, 28, 9, 9, H - 56);
    }
    // 4 Rear PSU wire pull handles
    for (p = [0 : 3]) {
      px = EAR_W + 34 + p * 68;
      box_at(px, D - 14, 48, 36, 14, 8);
    }
  }

  if (part == "all" || part == "dark_grille") {
    // 8 Front Hot-Swap 2.5" NVMe Drive Caddies + Honeycomb Fan Bays
    for (d = [0 : 7]) {
      dx = EAR_W + 18 + d * 24;
      nvme_caddy(dx, 2, 22, w = 20, h = 84);
    }
    // Right-half perforated intake honeycomb grille (simulated machined slots)
    louver_bank_x(EAR_W + 216, 4, 20, 178, 12, 108, blade_count = 7);
  }

  // Distinct generation satin anodized accent bezel bar along upper front face
  if (part == "all" || part == "trim_blue" || part == "trim_cyan" || part == "trim_amber") {
    if (part == "all" || part == TRIM_PART) {
      chamfer_box(EAR_W + 14, -4, 118, BODY_W - 28, 12, 34, c = 2.5);
    }
  }

  // Rear Dripless UQD Quick-Disconnect Supply (Blue) & Return (Red) Couplings
  if (part == "all" || part == "blue_coolant") {
    uqd_coupling(EAR_W + 332, D - 18, 56, od = 26, len = 48, dir = 1);
    uqd_coupling(EAR_W + 332, D - 18, 114, od = 22, len = 42, dir = 1);
  }
  if (part == "all" || part == "red_coolant") {
    uqd_coupling(EAR_W + 372, D - 18, 56, od = 26, len = 48, dir = 1);
    uqd_coupling(EAR_W + 372, D - 18, 114, od = 22, len = 42, dir = 1);
  }
}

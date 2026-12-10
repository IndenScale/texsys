// Supermicro 48U DLC-2 Liquid-Cooled AI Rack (800 x 1470 x 2260 mm)
// Bottom 4U 250kW In-Rack CDU + 8x 4U HGX Nodes + Top 2U Switch + 4U Power Shelf + Rear CDMs
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

W = 800;
D = 1470;
H = 2260;

module sm48u_part(part = "all") {
  if (part == "all" || part == "chassis") {
    // Base plinth, top roof header, 4 vertical posts, perforated side panels
    chamfer_box(0, 0, 0, W, D, 90, c = 6);
    chamfer_box(0, 0, H - 70, W, D, 70, c = 6);
    for (px = [0, W - 68]) {
      for (py = [0, D - 68]) {
        chamfer_box(px, py, 85, 68, 68, H - 150, c = 4);
      }
      box_at(px + 22, 68, 92, 20, D - 136, H - 165);
    }
    // 8 x 4U HGX node bodies
    for (ni = [0 : 7]) {
      z0 = 335 + ni * 200;
      chamfer_box(84, 72, z0, 632, 1110, 174, c = 4);
    }
    // Top 2U Spine Switch + 4U ORv3 Power Shelf
    chamfer_box(84, 72, 1955, 632, 1110, 92, c = 3);
    chamfer_box(84, 72, 2065, 632, 1110, 108, c = 3);
  }

  if (part == "all" || part == "trim_cyan") {
    // Bottom 4U 250kW In-Rack CDU fascia + 8x 4U HGX upper anodized satin bars
    chamfer_box(84, 54, 102, 632, 1126, 200, c = 4);
    for (ni = [0 : 7]) {
      z0 = 335 + ni * 200;
      chamfer_box(102, 46, z0 + 120, 596, 16, 36, c = 2.5);
    }
  }

  if (part == "all" || part == "dark_grille") {
    // 8x4U recessed NVMe caddy fronts + louver grilles + top 2U switch ports
    for (ni = [0 : 7]) {
      z0 = 335 + ni * 200;
      for (d = [0 : 7]) {
        nvme_caddy(106 + d * 26, 48, z0 + 22, w = 22, h = 84);
      }
      louver_bank_x(330, 50, z0 + 20, 366, 16, 94, blade_count = 6);
    }
    for (col = [0 : 23]) {
      osfp_cage(110 + col * 24, 52, 1972, w = 18, h = 24);
    }
  }

  if (part == "all" || part == "trim_green") {
    // Top 4U Power Shelf PSU LED/bezel strip + top switch NVIDIA trim
    chamfer_box(102, 48, 2022, 596, 12, 16, c = 2);
    chamfer_box(102, 48, 2085, 596, 16, 72, c = 3);
  }

  if (part == "all" || part == "stainless") {
    // Dual centrifugal pump volutes on 4U CDU front + analog gauges + leveling feet
    for (px = [245, 555]) {
      translate([px, 44, 200]) rotate([90, 0, 0]) cylinder(h = 44, d = 112, center = true, $fn = 20);
      ansi_flange(px, 24, 200, 128, 42, thick = 16, bolts = 6, axis = "Y");
    }
    // Pump pressure gauge dial housing at front center
    translate([400, 44, 222]) rotate([90, 0, 0]) cylinder(h = 22, d = 58, center = true, $fn = 18);
    // Node & CDU rack-ear vertical rails
    box_at(68, 52, 100, 22, 18, H - 180);
    box_at(W - 90, 52, 100, 22, 18, H - 180);
    for (fx = [60, W - 60]) {
      for (fy = [60, D - 60]) {
        translate([fx, fy, 0]) cylinder(h = 20, d = 56, $fn = 16);
      }
    }
    // Rear manifold tie brackets
    for (bz = [260, 760, 1260, 1760]) {
      box_at(160, D - 90, bz, 480, 22, 22);
    }
  }

  if (part == "all" || part == "glass_hmi") {
    chamfer_box(340, 40, 120, 120, 16, 72, c = 2);
  }

  if (part == "all" || part == "blue_coolant") {
    // Vertical rear Supply CDM header + 8 node UQD branch stubs + lower FWS flange
    translate([235, D - 135, 130]) cylinder(h = H - 240, d = 84, $fn = 20);
    ansi_flange(235, D - 20, 195, 148, 60, thick = 22, bolts = 8, axis = "Y");
    translate([235, D - 80, 195]) rotate([90, 0, 0]) cylinder(h = 130, d = 72, center = true, $fn = 18);
    for (ni = [0 : 7]) {
      z0 = 335 + ni * 200 + 87;
      uqd_coupling(235, D - 180, z0, od = 28, len = 140, dir = -1);
    }
  }

  if (part == "all" || part == "red_coolant") {
    // Vertical rear Return CDM header + 8 node UQD branch stubs + lower FWS flange
    translate([565, D - 135, 130]) cylinder(h = H - 240, d = 84, $fn = 20);
    ansi_flange(565, D - 20, 195, 148, 60, thick = 22, bolts = 8, axis = "Y");
    translate([565, D - 80, 195]) rotate([90, 0, 0]) cylinder(h = 130, d = 72, center = true, $fn = 18);
    for (ni = [0 : 7]) {
      z0 = 335 + ni * 200 + 87;
      uqd_coupling(565, D - 180, z0, od = 28, len = 140, dir = -1);
    }
  }
}

sm48u_part(PART);

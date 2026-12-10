// Carrier AquaForce 30XV 500-Ton Variable-Speed Air-Cooled Screw Chiller
// Dimensions: 13400 x 2260 x 2520 mm | 10 V-Coil Bays | 20 EC Axial Fans w/ Impellers & Wire Guards
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

L = 13400;
D = 2260;
H = 2520;
VFD_L = 1520;
BAY_L = (L - VFD_L) / 10; // ~1188 mm per V-coil bay

module carrier_30xv_part(part = "all") {
  if (part == "all" || part == "chassis") {
    // Welded structural I-beam base perimeter skid + cross-members
    chamfer_box(0, 0, 0, L, 180, 260, c = 8);
    chamfer_box(0, D - 180, 0, L, 180, 260, c = 8);
    chamfer_box(0, 160, 0, L, D - 320, 180, c = 6);
    // 11 vertical corner/bay mullions & upper top deck fan plate
    for (bi = [0 : 10]) {
      bx = VFD_L + bi * BAY_L - (bi == 10 ? 75 : 35);
      chamfer_box(bx, 10, 250, 75, D - 20, H - 510, c = 5);
    }
    chamfer_box(VFD_L - 20, 0, H - 280, L - VFD_L + 20, D, 95, c = 8);
    // Dual under-coil rotary screw compressor housings & insulated flood evaporator barrel
    translate([VFD_L + 1600, D * 0.5, 580]) rotate([0, 90, 0]) cylinder(h = 4600, d = 640, $fn = 24);
    translate([VFD_L + 7200, D * 0.5, 560]) rotate([0, 90, 0]) cylinder(h = 2400, d = 520, $fn = 20);
    // 20 Top Spun Axial Fan Shrouds (2 rows x 10 bays)
    for (bi = [0 : 9]) {
      fx = VFD_L + (bi + 0.5) * BAY_L;
      for (fy = [D * 0.27, D * 0.73]) {
        axial_fan_shroud(fx, fy, H - 200, outer_d = 940, height = 200);
      }
    }
  }

  if (part == "all" || part == "white_coat") {
    // Front (-X) Bolted Double-Door White VFD & Control Cabinet
    chamfer_box(20, 20, 255, VFD_L - 40, D - 40, H - 275, c = 12);
    // Reveal door seams + top rain visor lip
    chamfer_box(0, 0, H - 80, VFD_L + 20, D, 80, c = 8);
  }

  if (part == "all" || part == "dark_grille") {
    // 10 Angled/Louvered Condenser Coil Bays + Side Hail Guards (front -Y & rear +Y)
    for (bi = [0 : 9]) {
      bx = VFD_L + bi * BAY_L + 60;
      louver_bank_x(bx, 18, 420, BAY_L - 120, 70, H - 740, blade_count = 14);
      louver_bank_x(bx, D - 88, 420, BAY_L - 120, 70, H - 740, blade_count = 14);
      // Interior angled aluminum-finned V-coil cores visible inside open lower bays
      translate([bx + 40, 220, 620]) rotate([16, 0, 0]) cube([BAY_L - 80, 90, H - 960]);
      translate([bx + 40, D - 310, 620]) rotate([-16, 0, 0]) cube([BAY_L - 80, 90, H - 960]);
    }
    // VFD cabinet side radiator louver vents + rotary disconnect handle
    louver_bank_x(180, -4, 380, 520, 32, 620, blade_count = 8);
    // 20 Top Fan Rotors (5 pitched blades) & Concentric Wire Finger Guards
    for (bi = [0 : 9]) {
      fx = VFD_L + (bi + 0.5) * BAY_L;
      for (fy = [D * 0.27, D * 0.73]) {
        axial_fan_rotor_and_guard(fx, fy, H - 200, outer_d = 940, height = 200);
      }
    }
  }

  if (part == "all" || part == "stainless") {
    // VFD cabinet latches, hinges, crane rigging lifting lugs at 4 corners, evaporator flanges
    for (lx = [350, L - 350]) {
      for (ly = [45, D - 45]) {
        translate([lx, ly, 240]) cylinder(h = 110, d = 68, $fn = 14);
      }
    }
    box_at(-6, D * 0.44, 1080, 26, 260, 40);
    box_at(640, -12, 1180, 44, 24, 180);
  }

  if (part == "all" || part == "glass_hmi") {
    // Touchview HMI Display mounted on VFD front (-Y) panel
    chamfer_box(920, -10, 1280, 340, 22, 240, c = 4);
  }

  if (part == "all" || part == "blue_coolant") {
    // DN250 Chilled Water Supply Nozzle + ANSI Flange + Wafer Butterfly Valve
    translate([VFD_L + 1100, -160, 580]) rotate([90, 0, 0]) cylinder(h = 460, d = 273, center = true, $fn = 20);
    ansi_flange(VFD_L + 1100, -370, 580, 405, 210, thick = 32, bolts = 12, axis = "Y");
    butterfly_valve(VFD_L + 1100, -240, 580, pipe_od = 273, axis = "Y");
  }

  if (part == "all" || part == "red_coolant") {
    // DN250 Chilled Water Return Nozzle + ANSI Flange + Wafer Butterfly Valve
    translate([VFD_L + 1900, -160, 580]) rotate([90, 0, 0]) cylinder(h = 460, d = 273, center = true, $fn = 20);
    ansi_flange(VFD_L + 1900, -370, 580, 405, 210, thick = 32, bolts = 12, axis = "Y");
    butterfly_valve(VFD_L + 1900, -240, 580, pipe_od = 273, axis = "Y");
  }
}

carrier_30xv_part(PART);

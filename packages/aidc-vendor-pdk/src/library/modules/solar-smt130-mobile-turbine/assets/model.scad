// Solar Turbines SMT-130 Mobile Gas Turbine Generator Trailer (27740 x 3050 x 5750 mm | 16.5 MW)
PART = "all";
include <../../../../../cad/lib/aidc_cad_primitives.scad>;

L = 27740;
D = 3050;
H = 5750;

module solar_smt130_part(part = "all") {
  if (part == "all" || part == "chassis") {
    // Dual main longitudinal I-beam flatbed trailer chassis + cross bolsters + front kingpin deck
    chamfer_box(0, 280, 1180, L - 400, 320, 480, c = 12);
    chamfer_box(0, D - 600, 1180, L - 400, 320, 480, c = 12);
    chamfer_box(0, 120, 1520, L - 300, D - 240, 220, c = 10);
    // Generator enclosure module (rear half, L=15500..23900)
    chamfer_box(15600, 180, 1740, 8200, D - 360, 2600, c = 16);
    // Front landing support legs & rear stabilizer jacks
    for (lx = [3400, 4400, 24200]) {
      for (ly = [420, D - 420]) {
        box_at(lx, ly - 90, 0, 240, 180, 1240);
        box_at(lx - 60, ly - 150, 0, 360, 300, 90);
      }
    }
  }

  if (part == "all" || part == "yellow_solar") {
    // Signature Solar ochre turbine acoustic enclosure (L=6400..15400, H=1740..4480)
    chamfer_box(6400, 190, 1740, 9000, D - 380, 2720, c = 18);
    // Acoustic service doors with recessed frame seams
    for (di = [0 : 3]) {
      dx = 6850 + di * 2100;
      chamfer_box(dx, 145, 1940, 1450, 60, 2120, c = 10);
      chamfer_box(dx, D - 205, 1940, 1450, 60, 2120, c = 10);
    }
  }

  if (part == "all" || part == "stainless") {
    // Tall silver-grey air filter intake house (X=400..5800) with bolted panel ribs + exhaust diffuser stack
    chamfer_box(400, 120, 1740, 5400, D - 240, 3980, c = 20);
    // Flanged vertical turbine exhaust diffuser cylinder & silencer cone (X=11200, Z=4440..5750)
    translate([11400, D * 0.5, 4440]) cylinder(h = 1310, d1 = 2150, d2 = 1780, $fn = 28);
    ansi_flange(11400, D * 0.5, 4480, 2320, 0, thick = 48, bolts = 16, axis = "Z");
    ansi_flange(11400, D * 0.5, 5680, 1940, 0, thick = 44, bolts = 16, axis = "Z");
    // Maintenance safety guardrail along flatbed walkway & ladders
    for (pi = [0 : 9]) {
      px = 6200 + pi * 1850;
      box_at(px, 60, 1740, 55, 55, 1080);
    }
    box_at(6200, 60, 2780, 16800, 55, 55);
    box_at(6200, 60, 2260, 16800, 45, 45);
    // 12 brushed-aluminum truck wheel hubs/rims across 3 tandem axles
    for (ax = [18400, 20200, 22000]) {
      for (dy = [170, 520, D - 520, D - 170]) {
        truck_rim(ax, dy, 520, tire_od = 1040, width = 260);
      }
    }
  }

  if (part == "all" || part == "dark_grille") {
    // Weather-hood air intake louvers along filter house sides & turbine enclosure vents
    for (bi = [0 : 3]) {
      louver_bank_x(650 + bi * 1240, 90, 2150, 1020, 80, 3200, blade_count = 16);
      louver_bank_x(650 + bi * 1240, D - 170, 2150, 1020, 80, 3200, blade_count = 16);
    }
    // Exhaust diffuser bore shadow inside top cylinder
    translate([11400, D * 0.5, 5710]) cylinder(h = 50, d = 1580, $fn = 24);
  }

  if (part == "all" || part == "orange_hv") {
    // 13.8 kV Medium-Voltage Switchgear & Terminal Termination Cabinet at trailer rear (X=24100..27740)
    chamfer_box(24100, 260, 1740, 3640, D - 520, 2120, c = 14);
  }

  if (part == "all" || part == "rubber") {
    // 12 Heavy-Duty Semi-Trailer Tires across 3 Rear Tandem Axles (dual-wheel sets)
    for (ax = [18400, 20200, 22000]) {
      for (dy = [170, 520, D - 520, D - 170]) {
        truck_wheel(ax, dy, 520, tire_od = 1040, width = 280);
      }
    }
  }
}

solar_smt130_part(PART);

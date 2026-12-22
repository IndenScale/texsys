import { readFileSync } from "node:fs";
import { getVendorProductId, keyboardDefinitionV3ToVIADefinitionV3 } from "@the-via/reader";
import { Serial } from "@ijprest/kle-serial";

// Input is a strict JSON array of declarations. Both upstream readers get a fresh object.
const rows = JSON.parse(readFileSync(0, "utf8"));
const capture = (f) => {
  try {
    return { value: f() };
  } catch (err) {
    return { error: err.name, detail: String(err.message).slice(0, 384) };
  }
};
const result = rows.map((raw) => ({
  address: capture(() => getVendorProductId(raw)),
  via: capture(() => keyboardDefinitionV3ToVIADefinitionV3(structuredClone(raw))),
  kle: capture(() =>
    Serial.deserialize(structuredClone(raw.layouts.keymap)).keys.map((key) => {
      const {
        x,
        y,
        width,
        height,
        x2,
        y2,
        width2,
        height2,
        rotation_x,
        rotation_y,
        rotation_angle,
        labels,
        decal,
        stepped,
        nub,
      } = key;
      return {
        x,
        y,
        width,
        height,
        x2,
        y2,
        width2,
        height2,
        rotation_x,
        rotation_y,
        rotation_angle,
        labels,
        decal,
        stepped,
        nub,
      };
    }),
  ),
}));
process.stdout.write(JSON.stringify(result));

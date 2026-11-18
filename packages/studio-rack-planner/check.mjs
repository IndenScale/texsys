import { readFile } from "node:fs/promises";
import {
  defaults,
  plan,
  installationRecord,
  readSource,
  writeSource,
} from "./src/texsys_studio_rack_planner/assets/planner.ts";

const args = process.argv.slice(2);
if (args.length === 1 && args[0] === "--example") {
  process.stdout.write(writeSource(defaults));
} else if (args.length !== 1 || args[0].startsWith("-")) {
  console.error("Usage: node check.mjs <rack-plan.json> | --example");
  process.exitCode = 2;
} else {
  try {
    const inputs = readSource(await readFile(args[0], "utf8"));
    const result = plan(inputs);
    process.stdout.write(JSON.stringify(installationRecord(inputs, result), null, 2) + "\n");
    process.exitCode = result.issues.length ? 1 : 0;
  } catch (error) {
    console.error(args[0] + ": " + (error.cause ?? error.message));
    process.exitCode = 2;
  }
}

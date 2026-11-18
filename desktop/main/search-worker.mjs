import { parentPort, workerData } from "node:worker_threads";
import { scan } from "./search.mjs";
const { ctx, query, options, replacement } = workerData;
try {
  parentPort.postMessage({
    result: await scan(ctx, query, options, replacement, () =>
      parentPort.postMessage({ ready: true }),
    ),
  });
} catch (error) {
  parentPort.postMessage({ error: error.message });
}

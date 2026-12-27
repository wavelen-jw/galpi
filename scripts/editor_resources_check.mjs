import assert from "node:assert/strict";
import { canIdleLive, canWarmInParallel } from "../web/editorResources.ts";

// Run in a dedicated Node process, using the measured size of the chat entry.
const connection = { effectiveType: "3g", saveData: false };
const device = { connection, locks: {request() {}}, hardwareConcurrency: 4, deviceMemory: 4 };
const origin = "https://galpi.example";
const src = origin + "/work/assets/index-test.js";
const entry = { transferSize: 309933, encodedBodySize: 309633, responseStart: 600, responseEnd: 976 };
let response = entry;
Object.defineProperty(globalThis, "navigator", { value: device, configurable: true });
Object.assign(globalThis, {
  __ONEDIT_SHARED_CORE__: true, window: {indexedDB: {}}, location: {origin},
  document: {querySelector: () => ({src})}, matchMedia: () => ({matches: true}),
  performance: {
    now: () => 1800,
    getEntriesByName: (url, type) => url === src && type === "resource" && response ? [response] : [],
  },
});
assert.equal(canIdleLive(), true);
for (const sample of [
  null, {...entry, responseEnd: 1600}, {...entry, responseEnd: 600},
  {...entry, transferSize: 0}, {...entry, transferSize: 300}, {...entry, encodedBodySize: 24000},
]) {
  response = sample;
  assert.equal(canIdleLive(), false);
}
response = entry;
for (const type of ["slow-2g", "2g"]) {
  connection.effectiveType = type;
  assert.equal(canIdleLive(), false);
}
connection.effectiveType = "3g";
device.locks = undefined;
assert.equal(canWarmInParallel(), false);
assert.equal(canIdleLive(), false);
connection.effectiveType = "4g";
assert.equal(canIdleLive(), true);
connection.saveData = true;
assert.equal(canIdleLive(), false);

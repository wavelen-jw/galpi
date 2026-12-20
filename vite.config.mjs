import { createHash } from "node:crypto";
import { readFileSync, realpathSync } from "node:fs";
import { join } from "node:path";

// Resolve the pair once. The running server selects the same immutable release
// from the built stamp, never from a symlink a later build might have moved.
// Exercise a verified development pair without moving the public release selector.
const devKit = process.env.GALPI_ONEDIT_DEV_KIT;
if (devKit && !/^\d+\.\d+\.\d+$/.test(devKit)) throw Error("Invalid Onedit development version");
const kit = realpathSync(devKit ? join(".onedit/releases",devKit) : ".onedit/current");
const sdk = join(kit, "sdk/dist/index.js");
// An optional second, isolated SDK. Never substitute it for the personal editor.
const stamp = readFileSync(join(kit, "release.json"));
// The public 1.8.0 SDK covers both personal and shared sessions.
const liveDir = devKit === "1.8.1" ? join(kit, "sdk") : process.env.GALPI_LINK_SDK ||
  (JSON.parse(stamp).version === "1.8.0" ? join(kit, "sdk") : undefined);
const liveSdk = liveDir ? realpathSync(join(liveDir, "dist/index.js")) : sdk;
const hash = path => createHash("sha256").update(readFileSync(path)).digest("hex");
const liveManifest = liveDir && join(liveDir, "SDK-DIST-SHA256.json");
if (liveManifest) {
  const contents = JSON.parse(readFileSync(liveManifest, "utf8"));
  if (!contents["index.js"] || Object.entries(contents).some(([file, sha]) =>
    hash(join(liveDir, "dist", file)) !== sha)) throw Error("Invalid live editor SDK");
}
if (devKit && (JSON.parse(stamp).version !== devKit || kit !== join(realpathSync(".onedit/releases"),devKit)))
  throw Error("Mismatched Onedit development pair");
const release = createHash("sha256").update(stamp).digest("hex");
// Keep the ordinary, publicly released pair usable while report support
// is rolling out. The connected runtime must also advertise the capability.
const requests = JSON.parse(readFileSync(join(kit, "sdk/schema/request.schema.json"), "utf8"));
const prepare = requests.anyOf?.find(x => x.properties?.method?.const === "prepareDocument")
  ?.properties?.params?.anyOf ?? [];
const reportMode = prepare.some(x => x.properties?.reportMode?.const === "public-report-v1");
const fitPage = prepare.some(x => x.properties?.reportMode?.const === "public-report-v1" &&
  x.properties?.fitPage?.const === "uniform-line-spacing");

export default {
  resolve: { alias: { "onedit-ai-host-sdk": sdk, "onedit-live-sdk": liveSdk } },
  define: { __ONEDIT_RELEASE__: JSON.stringify(release), __ONEDIT_REPORT__: reportMode, __ONEDIT_FIT__: fitPage },
  plugins: [{
    name: "galpi-onedit-release",
    generateBundle() {
      if (!this.getModuleInfo(sdk)) this.error("Expected the paired Onedit SDK in the chat build");
      this.emitFile({ type: "asset", fileName: "onedit.json", source: stamp });
      if (liveManifest) {
        if (!this.getModuleInfo(liveSdk)) this.error("Missing live editor SDK");
        this.emitFile({ type: "asset", fileName: "onedit-live.sha256", source: hash(liveManifest) });
        const meta = JSON.parse(readFileSync(join(liveDir, "METADATA.json"), "utf8"));
        this.emitFile({ type: "asset", fileName: "onedit-live.app", source: meta.editor.app });
      }
    },
  }],
};

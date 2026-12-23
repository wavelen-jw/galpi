import { createHash } from "node:crypto";
import { readFileSync, realpathSync, readdirSync } from "node:fs";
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
// The public SDK covers both personal and shared sessions.
const useBundledSdk = ["1.8.1","2.0.1","2.0.4","2.0.5","2.0.7","2.0.9","2.0.10","2.0.17","2.0.18","2.0.19","2.0.21","2.0.26", "2.0.27", "2.0.29"].includes(devKit) || JSON.parse(stamp).version === "2.0.2";
const liveDir = useBundledSdk ? join(kit, "sdk") : process.env.GALPI_LINK_SDK ||
  (["1.8.0","2.0.0"].includes(JSON.parse(stamp).version) ? join(kit, "sdk") : undefined);
const liveSdk = liveDir ? realpathSync(join(liveDir, "dist/index.js")) : sdk;
const hash = path => createHash("sha256").update(readFileSync(path)).digest("hex");
// Optional collaboration-only patch. The personal SDK stays byte-identical.
const peerRuntime = process.env.GALPI_ONEDIT_PEER_RUNTIME;
const peerApp = peerRuntime && new Map([
  ["9481c13dd16a6dc5ab6a3d91ae0aa30d5bd9c6073209d4725aa93cf7d4e38dd2", "63f941da407f25d60530161ca88c047db77488d8c388e69e77762c1cfca2d7e4"],
  ["fba6964b0ed058d043767828710981b56c20d8e3e9d5f43b4932d005d5363a7a", "b50d94d6529be9115a40eb81ea315c808563bff8b7ce97b32bce2997e382ffed"],
  ["6d2a53440c838aa6cd237f5ad961d114b09e8ec334898bc9ed86caaded1158bd", "8ee40c8e3ab879fa2b319b50b7bfcb7b8984b8a576670a18519ec10da68173c7"],
]).get(hash(join(peerRuntime, "runtime-files.json")));
if (peerRuntime && (devKit !== "2.0.19" ||
    !peerApp ||
    hash(join(kit,"sdk/SDK-DIST-SHA256.json")) !== "af102342008445dfa47857e4801c59039517113d0aaa60fd0ccb6d9536aea745"))
  throw Error("Unexpected collaboration runtime or SDK");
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
  define: { __ONEDIT_MEMOS__: ["2.0.17","2.0.18","2.0.19","2.0.21","2.0.26", "2.0.27", "2.0.29"].includes(JSON.parse(stamp).version), __ONEDIT_HOST_OPEN__: ["2.0.9","2.0.10","2.0.17","2.0.18","2.0.19","2.0.21","2.0.26", "2.0.27", "2.0.29"].includes(JSON.parse(stamp).version), __ONEDIT_RELEASE__: JSON.stringify(release), __ONEDIT_REPORT__: reportMode, __ONEDIT_FIT__: fitPage },
  plugins: [{
    name: "galpi-onedit-release",
    generateBundle(_options, bundle) {
      // Only carry forward explicitly selected, trusted releases. Never copy
      // HTML, runtime stamps or maps. Exclude previously retained chunks.
      const current = Object.keys(bundle).filter(name => name.startsWith("assets/"));
      const previous = process.env.GALPI_PREVIOUS_DIST;
      if (previous) {
        const files = readdirSync(join(previous, "assets"), {withFileTypes:true});
        const listing = "galpi-current-assets.json";
        const names = readdirSync(previous).includes(listing)
          ? new Set(JSON.parse(readFileSync(join(previous, listing), "utf8"))) : null;
        for (const file of files) {
          const fileName = "assets/" + file.name;
          if (!file.isFile() || !/^[\w.-]+-[\w-]{8}\.(js|css|svg)$/.test(file.name)
              || (names && !names.has(fileName)) || bundle[fileName]) continue;
          this.emitFile({type:"asset",fileName,source:readFileSync(join(previous,fileName))});
        }
      }
      this.emitFile({type:"asset",fileName:"galpi-current-assets.json",source:JSON.stringify(current)});
      if (!this.getModuleInfo(sdk)) this.error("Expected the paired Onedit SDK in the chat build");
      this.emitFile({ type: "asset", fileName: "onedit.json", source: stamp });
      if (liveManifest) {
        if (!this.getModuleInfo(liveSdk)) this.error("Missing live editor SDK");
        this.emitFile({ type: "asset", fileName: "onedit-live.sha256", source: hash(liveManifest) });
        const meta = JSON.parse(readFileSync(join(liveDir, "METADATA.json"), "utf8"));
        this.emitFile({ type: "asset", fileName: "onedit-live.app", source: peerApp || meta.editor.app });
      }
    },
  }],
};

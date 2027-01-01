import { createHash } from "node:crypto";
import { readFileSync, realpathSync, readdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { brotliCompressSync, brotliDecompressSync, constants, gzipSync } from "node:zlib";

// Resolve the pair once. The running server selects the same immutable release
// from the built stamp, never from a symlink a later build might have moved.
// Exercise a verified development pair without moving the public release selector.
const devKit = process.env.GALPI_ONEDIT_DEV_KIT;
const liveKits = JSON.parse(readFileSync("galpi/onedit/live-kits.json", "utf8"));
const validKit = value => /^\d+\.\d+\.\d+$/.test(value) ||
  (/^\d+\.\d+\.\d+-galpi\.\d+$/.test(value) && Object.hasOwn(liveKits, value));
if (devKit && !validKit(devKit)) throw Error("Invalid Onedit development version");
const kit = realpathSync(devKit ? join(".onedit/releases",devKit) : ".onedit/current");
const sdk = join(kit, "sdk/dist/index.js");
const stamp = readFileSync(join(kit, "release.json"));
const hash = path => createHash("sha256").update(readFileSync(path)).digest("hex");
// Only the paired explicit-close kit may advertise live editing. A personal
// build still uses the same import alias but emits no live admission stamps.
if (process.env.GALPI_ONEDIT_PEER_RUNTIME || process.env.GALPI_LINK_SDK)
  throw Error("Use the paired Onedit 2.1 kit for collaboration");
const version = JSON.parse(stamp).version;
const galpiVersion = JSON.parse(readFileSync("package.json", "utf8")).version;
const paired = Object.hasOwn(liveKits, version);
const liveDir = paired ? join(kit, "sdk") : undefined;
const liveManifest = liveDir && join(liveDir, "SDK-DIST-SHA256.json");
if (liveManifest) {
  if (hash(liveManifest) !== liveKits[version].sdkManifest)
    throw Error("Mismatched live editor manifest");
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
  resolve: { alias: { "onedit-ai-host-sdk": sdk, "onedit-live-sdk": sdk } },
  define: {
    __ONEDIT_CELL_BREAKS__: paired && version.localeCompare("2.2.19","en",{numeric:true})>=0,
    __ONEDIT_SHARED_CORE__: paired && liveKits[version].coreCache === "shared-sha256-v1",
    __ONEDIT_210__: paired, __ONEDIT_MEMOS__: paired || ["2.0.17","2.0.18","2.0.19","2.0.21","2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32"].includes(JSON.parse(stamp).version), __ONEDIT_HOST_OPEN__: paired || ["2.0.9","2.0.10","2.0.17","2.0.18","2.0.19","2.0.21","2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32"].includes(JSON.parse(stamp).version), __ONEDIT_RELEASE__: JSON.stringify(release), __ONEDIT_REPORT__: reportMode, __ONEDIT_FIT__: fitPage },
  plugins: [{
    name: "galpi-onedit-release",
    async writeBundle({dir}) {
      // Keep the worker and its offline assets out of the ordinary chat entry.
      const {build} = await import("vite");
      await build({configFile:resolve("scripts/form_lab/vite.mjs"),
        build:{outDir:resolve(dir,"forms")}});

      // Vite copies public/ verbatim. Stamp only the built, downloadable guide.
      const file = join(dir, "about/index.html");
      const guide = readFileSync(file, "utf8");
      const marker = "<!--product-versions-->";
      if (guide.split(marker).length !== 2 || !/^\d+\.\d+\.\d+$/.test(galpiVersion) ||
          !validKit(version)) throw Error("Invalid Galpi or Onedit guide version");
      const escapeText = text => text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
      const packages = JSON.parse(readFileSync("package-lock.json", "utf8")).packages;
      const uses = {
        react: "대화와 문서함 등 화면 구성",
        "react-dom": "브라우저 화면 표시와 사용자 입력 처리",
        "react-markdown": "AI 답변과 메모의 마크다운 표시",
        "remark-gfm": "표·체크리스트·취소선 등 확장 문법 처리",
        "remark-parse": "문서 변환과 보고용 복사를 위한 마크다운 분석",
        unified: "문서 구조 분석과 변환 단계 연결",
        "micromark-util-encode": "보고용 복사 시 HTML 특수문자 처리",
        fflate: "HWPX 압축 파일에서 문서 내용 읽기",
      };
      const direct = [], indirect = [];
      Object.entries(packages).filter(([path, meta]) => path && !meta.dev).sort().forEach(([path, meta]) => {
        if (!path.startsWith("node_modules/") || path.includes("..")) throw Error("Invalid package path");
        const license = readdirSync(path).find(name => /^license(\.(txt|md))?$/i.test(name));
        if (!license) throw Error(`Missing license for ${path}`);
        const name = path.split("node_modules/").at(-1);
        const primary = Object.hasOwn(packages[""].dependencies, name) && path === "node_modules/" + name;
        if (!meta.license || !meta.version) throw Error(`Incomplete notice for ${path}`);
        const purpose = primary && Object.hasOwn(uses, name) ? `<small>${uses[name]}</small>` : "";
        const label = escapeText(name + " " + meta.version);
        (primary ? direct : indirect).push(`<details class="oss"><summary><span>${label}${purpose}</span><b>${escapeText(meta.license)}</b></summary><pre lang="en">${escapeText(readFileSync(join(path, license), "utf8"))}</pre></details>`);
      });
      const notices = direct.join("\n") +
        `<details><summary>하위 의존 라이브러리 ${indirect.length}개</summary>${indirect.join("\n")}</details>`;
      const product = guide.replace(marker, `<span>온AI 베타 ${galpiVersion}</span><span>온편집 ${version}</span>`)
        .replace("<!--web-licenses-->", () => notices);
      writeFileSync(file, product);
    },
    config(config) {
      if (config.base !== "/work/") return;
      return {build: {rollupOptions: {output: {
        manualChunks(id) {
          if (id.endsWith("/web/inviteStartup.ts")) return "invitation";
        },
      }}}};
    },
    transformIndexHtml(html, context) {
      if (!context.bundle || !html.includes('src="/work/assets/')) return;
      const start = Object.values(context.bundle).find(x => x.type === "chunk" && x.name === "invitation");
      if (!start || start.imports.length) throw Error("Invitation startup must be independent");
      // Static imports in the main bundle share this module instance. Keep
      // the CSP intact and let the browser run it before chat and CSS finish.
      return [{tag: "script", attrs: {
        type: "module", async: true, crossorigin: true, src: "/work/" + start.fileName,
      }, injectTo: "head"}];
    },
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
        this.emitFile({ type: "asset", fileName: "onedit-live.sha256", source: hash(liveManifest) });
        const meta = JSON.parse(readFileSync(join(liveDir, "METADATA.json"), "utf8"));
        if (meta.editor.app !== liveKits[version].app || !/^[a-f0-9]{64}$/.test(meta.editor.wasm))
          throw Error("Mismatched live editor build");
        this.emitFile({ type: "asset", fileName: "onedit-live.app", source: meta.editor.app });
        // Keep this transport variant outside the public /work/assets/ route.
        // Never rewrite the signed SDK or serve compressed bytes as a new URL.
        const raw = readFileSync(join(kit, "runtime/assets", meta.editor.wasm + "-rhwp_bg.wasm"));
        const sha = bytes => createHash("sha256").update(bytes).digest("hex");
        const br = brotliCompressSync(raw, {params:{[constants.BROTLI_PARAM_QUALITY]:10}});
        if (sha(raw) !== meta.editor.wasm || !brotliDecompressSync(br).equals(raw))
          throw Error("Invalid compressed editor engine");
        this.emitFile({ type: "asset", fileName: "onedit-live.wasm.br", source: br });
        this.emitFile({ type: "asset", fileName: "onedit-live.encoding.json",
          source: JSON.stringify({wasm:meta.editor.wasm, br:sha(br)}) });
        // No compression work per editor request. Only immutable runtime code,
        // never generated HTML, document bytes or an entry credential.
        const assets = join(kit, "runtime/assets");
        const emitted = new Set();
        for (const entry of readdirSync(assets, {withFileTypes:true})) {
          if (!entry.isFile() || !/^[a-f0-9]{64}-[\w.-]+\.(js|css)$/.test(entry.name)) continue;
          const code = readFileSync(join(assets, entry.name));
          if (code.length < 1024) continue;
          const fileName = "onedit-live." + sha(code) + ".gz";
          if (emitted.has(fileName)) continue;
          emitted.add(fileName);
          const zipped = gzipSync(code, {level:9});
          if (zipped.length < code.length) this.emitFile({type:"asset", fileName, source:zipped});
        }
      }
    },
  }],
};

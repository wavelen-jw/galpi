import {readFileSync} from "node:fs";
import config from "../../vite.config.mjs";
import {execFileSync} from "node:child_process";
import {resolve} from "node:path";

// This step only reads verified local dependencies. See README for offline setup.
const runtime=execFileSync("python3",["-B","scripts/form_lab/bundle.py"],{encoding:"utf8"}).trim();
const demo=name=>JSON.stringify(readFileSync(resolve("scripts/form_lab/examples",name+".hwpx")).toString("base64"));
export default {
  base:"./", root:resolve("scripts/form_lab"), publicDir:resolve("output/form-lab/browser-static",JSON.parse(runtime).stamp),
  resolve:config.resolve,define:{...config.define,__FORM_RUNTIME__:runtime,__DEMO_PRESS__:demo("press"),__DEMO_PLAN__:demo("plan")},
  esbuild:{jsx:"automatic"},worker:{format:"es"},
  build:{outDir:resolve("dist/forms"),emptyOutDir:true}
};

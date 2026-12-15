// rerank.mjs – local cross-encoder (bge-reranker-v2-m3, ONNX int8) via transformers.js, for rerank.py.
// Used when Python has no onnxruntime (e.g. Python 3.15 on Windows). Node.js is already there for mcp-local-rag.
//
//   node rerank.mjs --download                     download the model once into MODELS_DIR
//   echo {"query":"…","texts":["…"]} | node rerank.mjs --score     → {"scores":[…]}
//
// Env: MODELS_DIR (cache, = mcp-local-rag's CACHE_DIR), RERANK_MODEL, RERANK_DTYPE (q8), RERANK_MAX_TOKENS,
//      TRANSFORMERS_JS (path to @huggingface/transformers if it is not in ./node_modules), RERANK_OFFLINE=1.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const here = new URL(".", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");

function findTransformers() {
  const c = [process.env.TRANSFORMERS_JS, join(here, "node_modules", "@huggingface", "transformers")];
  // reuse the copy mcp-local-rag already installed through npx (no extra download)
  const caches = [process.env.npm_config_cache, process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, "npm-cache"),
                  join(homedir(), ".npm"), process.env.APPDATA && join(process.env.APPDATA, "npm-cache")].filter(Boolean);
  for (const cache of caches) {
    const npx = join(cache, "_npx");
    if (!existsSync(npx)) continue;
    for (const d of readdirSync(npx)) {
      const nm = join(npx, d, "node_modules");
      if (existsSync(join(nm, "mcp-local-rag"))) c.push(join(nm, "@huggingface", "transformers"));
    }
  }
  for (const p of c) {
    if (!p || !existsSync(join(p, "package.json"))) continue;
    const pkg = JSON.parse(readFileSync(join(p, "package.json"), "utf8"));
    const entry = pkg.exports?.["."]?.node?.import?.default || pkg.exports?.["."]?.node?.import || pkg.module || pkg.main;
    if (typeof entry === "string") return join(p, entry);
  }
  throw new Error("@huggingface/transformers not found – run mcp-local-rag once (npx) or: npm install --prefix app/reranker");
}

const args = process.argv.slice(2);
const MODEL = process.env.RERANK_MODEL || "onnx-community/bge-reranker-v2-m3-ONNX";
const MAXTOK = parseInt(process.env.RERANK_MAX_TOKENS || "384", 10);
const BATCH = 8;                        // the ONNX export may have a fixed batch of 8: always send exactly 8

const T = await import(pathToFileURL(findTransformers()).href);
if (process.env.MODELS_DIR) { T.env.cacheDir = process.env.MODELS_DIR; T.env.localModelPath = process.env.MODELS_DIR; }
T.env.allowRemoteModels = process.env.RERANK_OFFLINE !== "1";
const opts = { dtype: process.env.RERANK_DTYPE || "q8" };
const tok = await T.AutoTokenizer.from_pretrained(MODEL);
const model = await T.AutoModelForSequenceClassification.from_pretrained(MODEL, opts);

if (args.includes("--download")) {
  console.log(JSON.stringify({ ok: true, model: MODEL, dir: T.env.cacheDir }));
  process.exit(0);
}

const inp = JSON.parse(readFileSync(0, "utf8") || "{}");
const texts = (inp.texts || []).map(t => String(t || " ").replace(/\s+/g, " ").slice(0, 1500) || " ");
const scores = [];
for (let s = 0; s < texts.length; s += BATCH) {
  const part = texts.slice(s, s + BATCH);
  const n = part.length;
  while (part.length < BATCH) part.push(part[n - 1]);
  const enc = tok(new Array(BATCH).fill(inp.query || ""), { text_pair: part, padding: true, truncation: true, max_length: MAXTOK });
  const { logits } = await model(enc);
  const d = Array.from(logits.data), w = d.length / BATCH;
  for (let i = 0; i < n; i++) scores.push(d[i * w]);
}
process.stdout.write(JSON.stringify({ scores }));

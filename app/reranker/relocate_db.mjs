// relocate_db.mjs – rewrite the absolute book paths inside the RAG database after the MCP folder moved.
// Nothing is re-embedded: only the filePath column changes. LanceDB keeps the previous version, so it can be undone.
// Called by app/move_pc.py; uses the @lancedb/lancedb copy that mcp-local-rag already installed through npx.
//
//   node relocate_db.mjs --db <RAG_DB> --paths                       → {"rows":N,"files":[...distinct paths...],"version":V}
//   node relocate_db.mjs --db <RAG_DB> --from <old> --to <new> [--dry-run]
//                                                                    → {"files":N,"chunks":N,"missing":[...],"before":V,"after":V}
//   node relocate_db.mjs --db <RAG_DB> --undo <version>               → {"restored":V,"now":V}
//
// Env: LANCEDB_JS (folder of @lancedb/lancedb if it is not found automatically).
import { existsSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

function findLance() {
  const c = [process.env.LANCEDB_JS, join(here, "node_modules", "@lancedb", "lancedb")];
  const caches = [process.env.npm_config_cache, process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, "npm-cache"),
                  join(homedir(), ".npm"), process.env.APPDATA && join(process.env.APPDATA, "npm-cache")].filter(Boolean);
  for (const cache of caches) {
    const npx = join(cache, "_npx");
    if (!existsSync(npx)) continue;
    for (const d of readdirSync(npx)) {
      const nm = join(npx, d, "node_modules");
      if (existsSync(join(nm, "mcp-local-rag"))) c.push(join(nm, "@lancedb", "lancedb"));
    }
  }
  for (const p of c) if (p && existsSync(join(p, "package.json"))) return createRequire(join(p, "package.json"))(p);
  throw new Error("@lancedb/lancedb not found – run mcp-local-rag once (Build the RAG database or Jan) or: npm install --prefix app/reranker @lancedb/lancedb");
}

// Windows and Linux paths alike: compare case-insensitively with one kind of slash
const norm = s => String(s).replace(/[\\/]+/g, "/").replace(/\/$/, "").toLowerCase();
const sql = s => `'${String(s).replace(/'/g, "''")}'`;

export function mapPaths(paths, from, to) {
  const f = norm(from), sep = to.includes("\\") ? "\\" : "/", base = to.replace(/[\\/]+$/, "");
  const out = [];
  for (const p of paths) {
    const n = norm(p);
    if (!n.startsWith(f + "/")) continue;
    const rest = String(p).replace(/[\\/]+/g, "/").slice(f.length + 1).split("/").join(sep);
    out.push([p, base + sep + rest]);
  }
  return out;
}

const args = process.argv.slice(2);
const arg = k => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : undefined; };
const out = o => process.stdout.write(JSON.stringify(o));

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  try {
    const db = arg("--db");
    if (!db || !existsSync(db)) throw new Error(`RAG database not found: ${db}`);
    const lancedb = findLance();
    const conn = await lancedb.connect(db);
    if (!(await conn.tableNames()).includes("chunks")) throw new Error("table 'chunks' not found – is this the RAG_DB folder?");
    const t = await conn.openTable("chunks");
    const version = await t.version();
    const rows = await t.query().select(["filePath"]).toArray();
    const files = [...new Set(rows.map(r => r.filePath).filter(x => typeof x === "string"))];

    if (args.includes("--paths")) {
      out({ rows: rows.length, files, version });
    } else if (arg("--undo")) {
      const v = parseInt(arg("--undo"), 10);
      await t.checkout(v);
      await t.restore();
      out({ restored: v, now: await t.version() });
    } else {
      const from = arg("--from"), to = arg("--to");
      if (!from || !to) throw new Error("--from and --to are required");
      if (norm(from) === norm(to)) throw new Error("--from and --to are the same folder");
      const m = mapPaths(files, from, to);
      const moved = new Set(m.map(x => x[0]));
      const chunks = rows.filter(r => moved.has(r.filePath)).length;
      const missing = m.filter(([, d]) => !existsSync(d)).map(([, d]) => d);
      let after = version;
      if (!args.includes("--dry-run") && m.length) {
        for (let i = 0; i < m.length; i += 200) {            // keep each SQL statement small
          const part = m.slice(i, i + 200);
          const src = part.map(x => sql(x[0])), dst = part.map(x => sql(x[1]));
          await t.update({
            where: `\`filePath\` IN (${src.join(", ")})`,
            valuesSql: { filePath: `array_element([${dst.join(", ")}], CAST(array_position([${src.join(", ")}], \`filePath\`) AS BIGINT))` },
          });
        }
        after = await t.version();
      }
      out({ files: m.length, chunks, missing: missing.slice(0, 50), missingCount: missing.length,
            dryRun: args.includes("--dry-run"), before: version, after, sample: m.slice(0, 3) });
    }
  } catch (e) {
    process.stderr.write(`Error: ${e?.message || e}\n`);
    process.exit(1);
  }
}

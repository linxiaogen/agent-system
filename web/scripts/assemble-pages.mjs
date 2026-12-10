/**
 * 把 vite 的产物整理成 GitHub Pages 能直接发布的形状。
 *
 * Pages 的项目站点挂在 /<repo>/ 下，而我们的资源前缀还得是 /static/，
 * 所以构建时 base 设成 /<repo>/static/，产物再摆成：
 *
 *   dist-pages/
 *     index.html          ← 站点根
 *     static/
 *       demo.json         ← 没有后端时回放用
 *       assets/*.js|css
 *
 * 这样 index.html 里写的 /agent-system/static/assets/x.js 正好命中。
 */
import { existsSync, mkdirSync, renameSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "..", "dist-pages");
const staticDir = join(out, "static");

if (!existsSync(out)) {
  console.error(`找不到 ${out}，先跑 vite build --outDir dist-pages`);
  process.exit(1);
}

mkdirSync(staticDir, { recursive: true });

// vite 的 assets/ → static/assets/
const assets = join(out, "assets");
if (existsSync(assets)) {
  rmSync(join(staticDir, "assets"), { recursive: true, force: true });
  renameSync(assets, join(staticDir, "assets"));
}

// public/ 里的 demo.json 也归到 static/ 下（BASE_URL 指向 /static/）
for (const name of ["demo.json"]) {
  const from = join(out, name);
  if (existsSync(from)) {
    renameSync(from, join(staticDir, name));
  }
}

console.log("已整理为 Pages 结构：index.html + static/{assets,demo.json}");

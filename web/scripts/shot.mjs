/**
 * 无头截图：让我能自己看到页面渲染成什么样，不用等人截图。
 *
 * 用本机已装的 Chrome/Edge（puppeteer-core 不下载浏览器）。
 *
 * 用法：
 *   node scripts/shot.mjs --out ../.tmp/shots/main.png
 *   node scripts/shot.mjs --login agent-demo --click "历史快照" --out ../.tmp/shots/history.png
 *   node scripts/shot.mjs --click "找出这个项目里所有会写文件" --out ../.tmp/shots/team.png
 *
 * 除了存图，还会把页面的 console.error / pageerror 打出来——
 * React 崩了不会再表现为"白屏，猜"。
 */
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";

import puppeteer from "puppeteer-core";

const CHROME_CANDIDATES = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
];

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

function parseArgs(argv) {
  const parsed = { click: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (!token.startsWith("--")) continue;
    const key = token.slice(2);
    const next = argv[i + 1];
    if (key === "click") {
      if (next) parsed.click.push(next);
      i += 1;
    } else if (next && !next.startsWith("--")) {
      parsed[key] = next;
      i += 1;
    } else {
      parsed[key] = true;
    }
  }
  return parsed;
}

async function findBrowser(explicit) {
  const { existsSync } = await import("node:fs");
  const candidates = explicit ? [explicit] : CHROME_CANDIDATES;
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  throw new Error(`找不到浏览器，试过：${candidates.join(", ")}`);
}

const args = parseArgs(process.argv.slice(2));
const url = args.url ?? "http://127.0.0.1:8000/?view=runs";
const outPath = resolve(process.cwd(), args.out ?? "../.tmp/shots/app.png");
const width = Number(args.width ?? 1920);
const height = Number(args.height ?? 953);

const browser = await puppeteer.launch({
  executablePath: await findBrowser(args.browser),
  headless: true,
  args: ["--hide-scrollbars", "--force-device-scale-factor=1", "--no-first-run"],
});

try {
  const page = await browser.newPage();
  await page.setViewport({ width, height, deviceScaleFactor: 1 });

  if (args.theme) {
    await page.evaluateOnNewDocument((theme) => {
      try {
        localStorage.setItem("theme", theme);
      } catch {
        /* 隐私模式下 localStorage 可能不可用，忽略 */
      }
    }, String(args.theme));
  }

  const problems = [];
  page.on("console", (message) => {
    if (message.type() === "error") problems.push(`console.error: ${message.text()}`);
  });
  page.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
  page.on("requestfailed", (request) => {
    const failure = request.failure()?.errorText ?? "";
    // 我们主动关掉的 SSE 会报 ERR_ABORTED，属于正常收尾，不算页面问题
    if (request.url().includes("/events") && failure.includes("ERR_ABORTED")) return;
    problems.push(`requestfailed: ${request.url()} (${failure})`);
  });

  await page.goto(url, { waitUntil: "networkidle2", timeout: 30_000 });

  if (args.login) {
    await page.evaluate(async (password) => {
      await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
    }, String(args.login));
    await page.reload({ waitUntil: "networkidle2" });
  }

  // 等应用挂载（run 列表有内容）
  await page
    .waitForFunction(() => document.querySelector("aside button, .studio-frame") !== null, { timeout: 15_000 })
    .catch(() => problems.push("超时：run 列表一直是空的"));

  await sleep(Number(args.wait ?? 900));

  if (args.scroll) {
    await page.evaluate((where) => {
      const scroller = document.querySelector(".scroll-fade");
      if (!scroller) return;
      scroller.scrollTop = where === "bottom" ? scroller.scrollHeight : 0;
    }, String(args.scroll));
    await sleep(400);
  }

  for (const text of args.click) {
    const clicked = await page.evaluate((needle) => {
      const nodes = Array.from(document.querySelectorAll("button, a, [role=button]"));
      const hit = nodes.find((node) => (node.textContent ?? "").includes(needle));
      if (!hit) return false;
      hit.click();
      return true;
    }, text);
    console.log(clicked ? `  click: ${text}` : `  警示: 找不到「${text}」`);
    await sleep(700);
  }

  mkdirSync(dirname(outPath), { recursive: true });
  await page.screenshot({ path: outPath });
  console.log("  截图:", outPath);

  const visible = await page.evaluate(() => ({
    runs: document.querySelectorAll("aside button").length,
    blocks: document.querySelectorAll(".block-enter").length,
  }));
  console.log("  run 数:", visible.runs, "| 时间线块:", visible.blocks);

  if (problems.length) {
    console.log("\n页面问题：");
    for (const problem of problems) console.log("  -", problem);
    process.exitCode = 1;
  } else {
    console.log("  无 console.error / pageerror");
  }
} finally {
  await browser.close();
}

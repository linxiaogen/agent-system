/**
 * 无头截图（CDP 版）：给「不能 spawn 子进程」的环境用的后备方案。
 *
 * 为什么不直接用 `shot.mjs`：`shot.mjs` 靠 puppeteer 自己 launch 浏览器，
 * 而 launch 是通过 `child_process.spawn` + 管道完成的 —— 在受限沙箱里会被拒
 * （`spawn EPERM`）。这里换一种分工：
 *
 *   浏览器由外部启动（`chrome --headless=new --remote-debugging-port=9222`），
 *   本脚本只是一个 **CDP 客户端**：fetch 目标列表、WebSocket 发命令。
 *   全程不 spawn 任何子进程，所以不需要额外权限。
 *
 * 前提：先起一个带调试端口的 Chrome，例如
 *   chrome.exe --headless=new --remote-debugging-port=9222 \
 *              --user-data-dir=<工作区内目录> --no-first-run about:blank
 *
 * 用法（参数与 shot.mjs 保持一致，便于互换）：
 *   node scripts/cdp-shot.mjs --out ../.tmp/shots/main.png
 *   node scripts/cdp-shot.mjs --login agent-demo --theme light --out ../.tmp/shots/light.png
 *   node scripts/cdp-shot.mjs --click "接着聊" --out ../.tmp/shots/chat.png
 *   node scripts/cdp-shot.mjs --full-page --url "http://127.0.0.1:8000/?view=runs"
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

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

const args = parseArgs(process.argv.slice(2));
const endpoint = args.endpoint ?? "http://127.0.0.1:9222";
const url = args.url ?? "http://127.0.0.1:8000/?view=runs";
const outPath = resolve(process.cwd(), args.out ?? "../.tmp/shots/app.png");
const width = Number(args.width ?? 1920);
const height = Number(args.height ?? 953);

const targets = await (await fetch(`${endpoint}/json/list`)).json();
const target = targets.find((item) => item.type === "page");
if (!target) throw new Error("CDP 里没有可用的 page target");

const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((done, fail) => {
  socket.addEventListener("open", done, { once: true });
  socket.addEventListener("error", () => fail(new Error("WebSocket 连接失败")), { once: true });
});

let nextId = 0;
const waiting = new Map();
const problems = [];

socket.addEventListener("message", (message) => {
  const payload = JSON.parse(message.data);
  if (payload.id && waiting.has(payload.id)) {
    const { resolve: done, reject } = waiting.get(payload.id);
    waiting.delete(payload.id);
    if (payload.error) reject(new Error(`${payload.error.message}`));
    else done(payload.result);
    return;
  }
  if (payload.method === "Runtime.consoleAPICalled" && payload.params.type === "error") {
    problems.push(`console.error: ${payload.params.args.map((a) => a.value ?? a.description ?? "").join(" ")}`);
  }
  if (payload.method === "Runtime.exceptionThrown") {
    problems.push(`pageerror: ${payload.params.exceptionDetails.text}`);
  }
  if (payload.method === "Log.entryAdded" && payload.params.entry.level === "error") {
    problems.push(`log: ${payload.params.entry.text}`);
  }
});

function send(method, params = {}) {
  const id = ++nextId;
  return new Promise((done, reject) => {
    waiting.set(id, { resolve: done, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expression) {
  const result = await send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  return result.result?.value;
}

await send("Page.enable");
await send("Runtime.enable");
await send("Log.enable");
// 同一个浏览器实例里 cookie 会跨调用留存；要看"未登录"的样子需要显式清掉
if (args["clear-cookies"]) {
  await send("Network.enable");
  await send("Network.clearBrowserCookies");
}
await send("Emulation.setDeviceMetricsOverride", {
  width,
  height,
  deviceScaleFactor: 1,
  mobile: false,
});

await send("Page.navigate", { url });
await sleep(Number(args.wait ?? 1500));

if (args.login) {
  const ok = await evaluate(`
    (async () => {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: ${JSON.stringify(String(args.login))} }),
      });
      return response.ok;
    })()
  `);
  console.log("  登录:", ok ? "成功" : "失败");
  await send("Page.reload");
  await sleep(1200);
}

if (args.theme) {
  await evaluate(
    `(() => { try { localStorage.setItem("theme", ${JSON.stringify(String(args.theme))}); } catch {} })()`
  );
  await send("Page.reload");
  await sleep(1200);
}

for (const text of args.click) {
  const clicked = await evaluate(`
    (() => {
      const needle = ${JSON.stringify(String(text))};
      const nodes = Array.from(document.querySelectorAll("button, a, [role=button]"));
      const hit = nodes.find((node) => (node.textContent ?? "").includes(needle));
      if (!hit) return false;
      hit.click();
      return true;
    })()
  `);
  console.log(clicked ? `  click: ${text}` : `  警示: 找不到「${text}」`);
  await sleep(700);
}

const stats = await evaluate(`
  ({
    runs: document.querySelectorAll("aside button").length,
    blocks: document.querySelectorAll(".block-enter").length,
    text: (document.body.innerText || "").slice(0, 160).replace(/\\s+/g, " "),
  })
`);

const shot = await send("Page.captureScreenshot", {
  format: "png",
  captureBeyondViewport: Boolean(args["full-page"]),
});
mkdirSync(dirname(outPath), { recursive: true });
writeFileSync(outPath, Buffer.from(shot.data, "base64"));
console.log("  截图:", outPath);
console.log("  run 数:", stats?.runs ?? "?", "| 时间线块:", stats?.blocks ?? "?");
console.log("  首屏文字:", stats?.text ?? "");

if (problems.length) {
  console.log("\n页面问题：");
  for (const problem of problems) console.log("  -", problem);
  process.exitCode = 1;
} else {
  console.log("  无 console.error / pageerror");
}

socket.close();

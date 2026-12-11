import fs from "node:fs";
import path from "node:path";
import puppeteer from "puppeteer-core";

// Read the renderer from the frozen experiment directory, outside the editable copy.
const [template, workspace] = process.argv.slice(2);
const read = (name) => fs.readFileSync(path.join(workspace, name), "utf8");
const html = fs.readFileSync(template, "utf8")
  .replace("/* GAME_RULES */", () => read("game.js"))
  .replace("/* GAME_CONTROLS */", () => read("controls.js"));
const executablePath = [
  process.env.BROWSER_BIN,
  process.env.ProgramFiles && path.join(process.env.ProgramFiles, "Google/Chrome/Application/chrome.exe"),
  process.env["ProgramFiles(x86)"] && path.join(process.env["ProgramFiles(x86)"], "Microsoft/Edge/Application/msedge.exe"),
  "/usr/bin/chromium", "/usr/bin/google-chrome",
].find((candidate) => candidate && fs.existsSync(candidate));
const browserURL = process.env.BREAKOUT_BROWSER_URL;
const browser = browserURL ? await puppeteer.connect({browserURL}) :
  await puppeteer.launch({executablePath, headless: true, timeout: 10000,
    args: ["--no-first-run", "--disable-crash-reporter"]});
const context = await browser.createBrowserContext();
try {
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  await page.setViewport({width: 720, height: 480, hasTouch: true});
  // Observe the paddle actually drawn on the canvas, independent of the input handlers.
  await page.evaluateOnNewDocument(() => {
    const original = CanvasRenderingContext2D.prototype.roundRect;
    CanvasRenderingContext2D.prototype.roundRect = function(x, y, w, h, ...rest) {
      if (y === 303 && w === 106 && h === 8) window.drawnPaddle = (x + w / 2) / 720;
      return original.call(this, x, y, w, h, ...rest);
    };
  });
  await page.goto("data:text/html;base64," + Buffer.from(html).toString("base64"));
  await page.waitForFunction(() => Number.isFinite(window.drawnPaddle));
  const canvas = await page.$("canvas");
  const box = await canvas.boundingBox();
  const x = (fraction) => Math.round(box.x + box.width * fraction);
  const y = Math.round(box.y + box.height / 2);
  const position = () => page.evaluate(() => new Promise(resolve =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve(window.drawnPaddle)))));
  const checks = [];
  async function observe(id, expected) {
    const actual = await position();
    checks.push({id, expected, actual, ok: Math.abs(actual - expected) < 0.003});
  }
  await page.keyboard.press("ArrowLeft");
  await observe("key-left", 0.445);
  await page.keyboard.press("ArrowRight");
  await observe("key-right", 0.5);
  await page.touchscreen.tap(x(0.2), y);
  await observe("tap-left", 0.445);
  const beforeRight = await position();
  await page.touchscreen.tap(x(0.8), y);
  await observe("tap-right", beforeRight + 0.055);
  await page.touchscreen.touchStart(x(0.40), y);
  await page.touchscreen.touchMove(x(0.65), y);
  await observe("drag-move", 0.65);
  await page.touchscreen.touchMove(x(0.72), y);
  await observe("drag-follow", 0.72);
  const beforeRelease = await position();
  await page.touchscreen.touchEnd();
  await observe("drag-release", beforeRelease);
  process.stdout.write(JSON.stringify(checks));
} finally {
  await context.close();
  if (browserURL) await browser.disconnect();
  else await browser.close();
}

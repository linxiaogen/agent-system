// Run the fixed suite against a frozen copy supplied on stdin. Return only primitive observations.
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(0, "utf8");
const suite = [
  ["same-brick", "同一块砖只计一次分", 'hitBrick(s, 1); hitBrick(s, 1); return s.score;', 10],
  ["distinct", "两块砖分别计分", 'hitBrick(s, 1); hitBrick(s, 2); return s.score;', 20],
  ["keyboard", "左右移动挡板", 'const x = s.paddle; movePaddle(s, "left"); const l = s.paddle; movePaddle(s, "right"); return l < x && s.paddle > l;', true],
  ["restart", "重新开始清零", 'hitBrick(s, 1); const fresh = newGame(); return fresh.score === 0 && fresh.broken.length === 0;', true],
];
const results = suite.map(([id, title, body, expected]) => {
  try {
    const actual = vm.runInNewContext(source + "\n;(() => { const s = newGame(); " + body + " })()",
      Object.create(null), { timeout: 250, contextCodeGeneration: { strings: false, wasm: false },
        microtaskMode: "afterEvaluate" });
    const observed = ["number", "boolean"].includes(typeof actual) ? actual : null;
    return { id, title, expected, actual: observed, ok: actual === expected };
  } catch {
    return { id, title, expected, actual: null, ok: false, error: "游戏逻辑执行失败" };
  }
});
const sequence = process.argv[2];
if (sequence !== undefined) {
  if (!/^[AB]{1,16}$/.test(sequence)) throw new Error("Invalid collision sequence");
  const context = vm.createContext(Object.create(null), {
    codeGeneration: { strings: false, wasm: false }, microtaskMode: "afterEvaluate"
  });
  let ready = true;
  try {
    vm.runInContext(source + "\n;const trialState = newGame();", context, {timeout: 250});
  } catch { ready = false; }
  for (const [index, brick] of [...sequence].entries()) {
    let actual = null;
    if (ready) {
      try {
        const brickId = brick === "A" ? 1 : 2;
        const score = vm.runInContext(`hitBrick(trialState, ${brickId}); trialState.score`, context, {timeout: 250});
        if (Number.isFinite(score)) actual = score;
      } catch { ready = false; }
    }
    results.push({id: `collision-${index + 1}`, title: `第 ${index + 1} 步 · 砖 ${brick}`, actual});
  }
}
process.stdout.write(JSON.stringify(results));

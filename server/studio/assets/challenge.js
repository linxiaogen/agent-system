// Breakout challenge. Score, broken bricks and paddle position belong to one game.
function newGame() {
  return { score: 0, broken: [], paddle: 0.5 };
}

function hitBrick(state, brick) {
  if (state.broken.at(-1) === brick) return;
  state.score += 10;
  state.broken.push(brick);
}

function movePaddle(state, direction) {
  const delta = direction === "left" ? -0.055 : direction === "right" ? 0.055 : 0;
  state.paddle = Math.min(0.91, Math.max(0.09, state.paddle + delta));
}

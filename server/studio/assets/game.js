// Breakout rules. The renderer can report contact with the same brick on two frames.
// One brick is worth ten points. Positions are normalized to the interval [0, 1].
function newGame() {
  return { score: 0, broken: [], paddle: 0.5 };
}

function hitBrick(state, brick) {
  state.score += 10;
  if (!state.broken.includes(brick)) {
    state.broken.push(brick);
  }
}

function movePaddle(state, direction) {
  const delta = direction === "left" ? -0.055 : direction === "right" ? 0.055 : 0;
  state.paddle = Math.min(0.91, Math.max(0.09, state.paddle + delta));
}

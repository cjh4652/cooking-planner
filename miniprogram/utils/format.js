function money(value) {
  const n = Number(value || 0);
  return n.toFixed(1).replace(/\.0$/, "");
}

function quantity(value) {
  const n = Number(value || 0);
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 10) / 10);
}

function difficulty(value) {
  const n = Math.max(1, Math.min(3, Number(value || 1)));
  return ["", "轻松", "适中", "有挑战"][n];
}

module.exports = {
  difficulty,
  money,
  quantity,
};

// Espace insécable avant « : ; ! ? » et dans les guillemets (correction de Pascal du 15/11/2026).
const test = require("node:test");
const assert = require("node:assert");
const { typoFr } = require("../sortie.js");

test("aucune ligne ne peut commencer par un deux-points", () => {
  assert.strictEqual(typoFr("tout seuls : il faut ; vraiment ? oui !"), "tout seuls\u00A0: il faut\u00A0; vraiment\u00A0? oui\u00A0!");
  assert.strictEqual(typoFr("« oui »"), "«\u00A0oui\u00A0»");
});

test("les adresses et les heures restent intactes", () => {
  assert.strictEqual(typoFr("https://x.fr à 15 h 55"), "https://x.fr à 15 h 55");
});

// Run through onyx_initiative.py. Only the local duel checkout supplies game logic.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const [, , checkout, command] = process.argv;
require(path.resolve(checkout, "web/engine.js"));
require(path.resolve(checkout, "web/combat.js"));

const left = 1, right = 2, punch = 4, guard = 16;
function scene(game) {
  const { tick, rival, player } = game;
  return { tick, hp: rival.hp, heals: rival.heals, distance: rival.x - player.x };
}

function firstRecovery(seed, challenge) {
  const game = new ArcadeFight(seed, true, true);
  const { player, rival } = game;
  let start;
  while (!game.roundOver) {
    // The CPU chooses when to heal. Both scripts wait for 12 visible ticks
    // before one tries to interrupt the recovery and the other keeps guarding.
    let input = guard;
    if (rival.hp > 69 || (challenge && rival.action === "heal" && rival.elapsed >= 12)) {
      input = player.duration ? 0 : punch;
    }
    game.step(input);
    if (!start && rival.action === "heal") start = scene(game);
    if (!start) continue;
    const row = game.timeline.find(r => r.side === "rival" && r.action === "heal");
    if (row.outcome === "pending") continue;
    assert.ok(["healed", "interrupted"].includes(row.outcome));
    const healed = row.outcome === "healed";
    assert.ok(game.events.some(e => healed
      ? e.type === "heal" && e.actor === rival && e.amount > 0
      : e.type === "interrupt" && e.actor === player));
    return { seed, start, outcome: row.outcome, end: row.endTick };
  }
  throw new Error("No confirmed recovery outcome");
}

// Rebuild the same test scene from legal inputs. The probe measures distance only.
const fight = new ArcadeFight(91);
for (let t = 0; t < 35; t++) fight.step(left, left);
for (let n = 0; n < 4; n++) {
  fight.step(punch, 0);
  for (let t = 0; t < 43; t++) fight.step(0, 0);
}
while (fight.rival.x - fight.player.x < 560 && !fight.roundOver) fight.step(left, 0);
fight.step(0, 0);
const before = scene(fight);
if (command === "collect") {
  const histories = { "onyx:a": [], "onyx:b": [] };
  for (let seed = 41; seed <= 46; seed++) {
    const a = firstRecovery(seed, true), b = firstRecovery(seed, false);
    assert.deepEqual(a.start, b.start);
    histories["onyx:a"].push(a);
    histories["onyx:b"].push(b);
  }
  console.log(JSON.stringify({ before, histories }));
} else {
  assert.ok(["create_distance", "wait"].includes(command));
  for (let t = 0; t < 20; t++) fight.step(0, command === "create_distance" ? right : 0);
  console.log(JSON.stringify({ before, after: scene(fight) }));
}

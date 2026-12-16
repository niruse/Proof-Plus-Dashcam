const { test } = require("node:test");
const assert = require("node:assert/strict");
const L = require("../custom_components/proof_plus/www/car-trips-card.js");
const trip = (start, km, extra = {}) => ({ start, end: start, distance_km: km, duration_min: 10, top_speed: 80, speeding: 0, known_limit_km: km / 2, ...extra });

test("the week runs Sunday to Saturday and counts each day once", () => {
  const days = L.weekDays([trip("2026-12-16T08:24:20+02:00", 22.5, { speeding: 1 }), trip("2026-12-13T23:59:00+02:00", 2), trip("2026-12-12T10:00:00+02:00", 9)], "2026-12-16");
  assert.deepEqual(days.map((d) => d.day), ["2026-12-13", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19"]);
  assert.deepEqual(days.map((d) => d.km), [2, 0, 0, 22.5, 0, 0, 0]);
  assert.equal(days[3].speeding, 1);
});
test("Sunday and Saturday are in the right week", () => {
  assert.equal(L.weekDays([], "2026-12-13")[0].day, "2026-12-13");
  assert.equal(L.weekDays([], "2026-12-19")[0].day, "2026-12-13");
  assert.equal(L.weekDays([], "2027-01-01")[0].day, "2026-12-27");
});
test("sums and times", () => {
  const s = L.sum([trip("a", 1.1), trip("b", 2.2, { top_speed: 103 })]);
  assert.deepEqual([s.trips, s.km, s.min, s.top], [2, 3.3, 20, 103]);
  assert.equal(L.duration(45, L.T.en), "45 min");
  assert.equal(L.duration(125, L.T.en), "2:05 h");
});
test("today follows the home's time zone", () => {
  assert.equal(L.todayIn("Asia/Jerusalem", new Date("2026-12-15T22:30:00Z")), "2026-12-16");
});
test("a route splits at speeding without a hole", () => {
  const parts = L.routeParts([[1, 0, 0, 50, false], [2, 0, 1, 50, false], [3, 0, 2, 99, true], [4, 0, 3, 99, true], [5, 0, 4, 50, false]]);
  assert.deepEqual(parts.map((p) => [p.over, p.points.length]), [[false, 2], [true, 3], [false, 2]]);
  assert.deepEqual(L.routeParts([]), []);
});
test("language from the config, with or without quotes, else the user's", () => {
  assert.equal(L.langOf("'he-IL'", { language: "en" }), "he");
  assert.equal(L.langOf("'ru-RU'"), "ru");
  assert.equal(L.langOf(undefined, { language: "fr" }), "en");
});
test("every language has the same texts, and names are escaped", () => {
  for (const l of ["en", "ru"]) assert.deepEqual(Object.keys(L.T[l]).sort(), Object.keys(L.T.he).sort());
  assert.equal(L.esc('<b a="1">'), "&lt;b a=&quot;1&quot;&gt;");
});
test("the dashcam's own entities are found, and a chosen one stays", () => {
  const e = (entity_id, device_id, translation_key, platform = "proof_plus") => ({ entity_id, device_id, translation_key, platform });
  const all = Object.fromEntries([e("sensor.a_week", "d1", "driven_this_week"), e("sensor.renamed", "d1", "last_trip"), e("binary_sensor.a_ign", "d1", "ignition"),
    e("sensor.a_speed", "d1", "speed"), e("sensor.b_speed", "d2", "speed"), e("sensor.x", "d1", "speed", "other")].map((x) => [x.entity_id, x]));
  assert.deepEqual(L.complete({ entity: "sensor.a_week", speed: "sensor.mine" }, all),
    { entity: "sensor.a_week", last_trip: "sensor.renamed", ignition: "binary_sensor.a_ign", speed: "sensor.mine" });
  assert.deepEqual(L.complete({ entity: "sensor.gone" }, {}), { entity: "sensor.gone" });
});

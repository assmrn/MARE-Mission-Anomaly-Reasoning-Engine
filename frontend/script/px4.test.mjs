import { test } from "node:test";
import assert from "node:assert/strict";
import { readLink, usePx4, pair, disconnect } from "../src/services/px4.ts";
import fs from "node:fs";
const sample = JSON.parse(
  fs.readFileSync(new URL("./sitl-sample.json", import.meta.url), "utf8"),
);
const flush = () => new Promise((resolve) => setImmediate(resolve));
const reply = (data) => ({ ok: true, status: 200, json: async () => data });

// The browser deducts response latency from the heartbeat budget. Advance the
// monotonic clock and browser timeouts together, independent of CI load.
function browserClock(t) {
  let now = 0;
  t.mock.timers.enable({ apis: ["setTimeout"] });
  t.mock.method(performance, "now", () => now);
  return async (ms) => {
    now += ms;
    t.mock.timers.tick(ms);
    await flush();
  };
}

test("Actual SIH telemetry matches the UI contract", () => {
  const { vehicle: v } = readLink(sample);
  assert.equal(v.system_id, 1);
  assert.equal(v.armed, false);
  assert.ok(v.position.lat > 47);
  assert.ok(v.telemetry.voltage_v > 0);
  assert.equal(v.assessment.rules.propulsion, "UNKNOWN");
});
test("No live state from malformed, missing, or stale telemetry", () => {
  for (const v of [
    null,
    { ...sample.vehicle, heartbeat_age_ms: 3001 },
    { ...sample.vehicle, system_id: 0 },
    { ...sample.vehicle, position: { ...sample.vehicle.position, lat: 93 } },
  ]) {
    assert.throws(() => readLink({ ...sample, vehicle: v }));
  }
  assert.throws(() => readLink({ ...sample, state: "waiting" }));
});
test("Expiry drops fields and does not restore demo readings on error", async (t) => {
  const advance = browserClock(t);
  const late = {
    ...sample,
    vehicle: { ...sample.vehicle, heartbeat_age_ms: 2830 },
  };
  t.mock.method(globalThis, "fetch", async () => reply(late));
  try {
    pair("test");
    await flush();
    await advance(169);
    assert.equal(usePx4.getState().state, "connected");
    await advance(1);
    assert.equal(usePx4.getState().state, "lost");
    assert.match(usePx4.getState().reason, /Browser telemetry expired/);
    assert.equal(usePx4.getState().control, undefined);
    assert.equal(usePx4.getState().vehicle, null);
    assert.deepEqual(usePx4.getState().history, []);
    globalThis.fetch.mock.mockImplementation(async () => ({
      ok: false,
      status: 401,
    }));
    pair("wrong");
    await flush();
    assert.equal(usePx4.getState().state, "error");
    assert.equal(usePx4.getState().vehicle, null);
  } finally {
    disconnect();
  }
});
test("A first response already expired in transit cannot publish a live reading", async (t) => {
  const advance = browserClock(t);
  let finish;
  t.mock.method(
    globalThis,
    "fetch",
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  try {
    pair("test");
    await advance(200);
    finish(
      reply({
        ...sample,
        vehicle: { ...sample.vehicle, heartbeat_age_ms: 2830 },
      }),
    );
    await flush();
    assert.equal(usePx4.getState().state, "error");
    assert.match(usePx4.getState().reason, /Heartbeat expired/);
    assert.equal(usePx4.getState().vehicle, null);
    assert.deepEqual(usePx4.getState().history, []);
  } finally {
    disconnect();
  }
});
test("Disconnect discards pending responses", async (t) => {
  let answer;
  t.mock.method(
    globalThis,
    "fetch",
    () =>
      new Promise((resolve) => {
        answer = resolve;
      }),
  );
  pair("test");
  disconnect();
  answer(reply(sample));
  await flush();
  assert.equal(usePx4.getState().state, "demo");
  assert.equal(usePx4.getState().vehicle, null);
});

test("Plot bridges only short, bracketed jitter without changing source observations", async () => {
  const { chart } = await import("../src/services/px4.ts");
  const data = [0, 500, 1000, 2100, 3300, 4000].map((t, i) => ({
    t,
    powerW: [0, null, 100, null, 60, null][i],
  }));
  assert.deepEqual(
    chart(data, "powerW").map((x) => x.powerW),
    [0, 50, 100, null, 60, null],
  );
  assert.equal(data[1].powerW, null);
});
test("Only persisted draft geometry returns after planner reload", async () => {
  const values = new Map();
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (k) => values.get(k),
      setItem: (k, v) => values.set(k, v),
    },
  });
  const { useMissionStore } =
    await import("../src/store/missionStore.ts?first");
  for (const kind of ["origin", "waypoint", "destination"])
    useMissionStore.getState().placePoint(kind, 47, 8);
  const { useMissionStore: next } =
    await import("../src/store/missionStore.ts?reload");
  assert.deepEqual(
    next.getState().points.map((x) => x.kind),
    ["origin", "waypoint", "destination"],
  );
  assert.equal(next.getState().status, "PLANNED");
  delete globalThis.localStorage;
});
test("Public and demo clients cannot submit controls", async (t) => {
  const { unlock, command } = await import("../src/services/px4.ts");
  const network = t.mock.method(globalThis, "fetch", async () => {
    throw Error("network reached");
  });
  await assert.rejects(unlock("ignored"), /local/);
  await assert.rejects(command("arm"), /Unlock/);
  assert.equal(network.mock.callCount(), 0);
});
test("Planner requires an armed airborne Hold with a position", async () => {
  const { canUploadMission } = await import("../src/services/px4.ts");
  const v = {
    ...sample.vehicle,
    armed: true,
    flight_mode: "Hold",
    telemetry: { ...sample.vehicle.telemetry, phase: "FLIGHT" },
  };
  assert.equal(canUploadMission(v), true);
  for (const change of [
    { flight_mode: "Takeoff" },
    { flight_mode: "Position" },
    { armed: false },
    { position: null },
    { telemetry: { phase: "TAKEOFF" } },
    { telemetry: { phase: "GROUND" } },
  ])
    assert.equal(canUploadMission({ ...v, ...change }), false);
});
test("Brief poll loss blanks readings and cannot move the heartbeat expiry", async (t) => {
  const advance = browserClock(t);
  let count = 0;
  const nearExpiry = {
    ...sample,
    vehicle: { ...sample.vehicle, heartbeat_age_ms: 1830 },
  };
  t.mock.method(globalThis, "fetch", async () => {
    if (count++ === 0) return reply(nearExpiry);
    if (count === 2) throw new TypeError("transport temporarily unavailable");
    return new Promise(() => {});
  });
  try {
    pair("test");
    await flush();
    await advance(500);
    assert.equal(usePx4.getState().vehicle, null);
    assert.equal(usePx4.getState().state, "error");
    await advance(200);
    assert.equal(count, 3);
    await advance(470);
    assert.equal(usePx4.getState().state, "lost");
  } finally {
    disconnect();
  }
});

test("Legacy vibration suppressed and untrusted extended fields rejected", () => {
  const v = sample.vehicle;
  assert.equal(readLink(sample).vehicle.telemetry.vibration_m_s2, null);
  for (const patch of [
    { pwm: { "0:0": 1400 } },
    { loss_pct: 101 },
    { telemetry: { ...v.telemetry, rpm: ["healthy"] } },
    {
      assessment: {
        ...v.assessment,
        rules: { ...v.assessment.rules, charge: "SAFE" },
      },
    },
  ]) {
    assert.throws(() => readLink({ ...sample, vehicle: { ...v, ...patch } }));
  }
  assert.throws(() =>
    readLink({ ...sample, control: { enabled: true, unlocked: "yes" } }),
  );
  const telemetry = {
    ...v.telemetry,
    coning_rad2: 4,
    gyro_vibration_rad_s: 3,
    vibration_m_s2: 0,
    current_a: 10,
    power_w: null,
  };
  assert.equal(
    readLink({ ...sample, vehicle: { ...v, telemetry } }).vehicle.telemetry
      .vibration_m_s2,
    0,
  );
  assert.throws(() =>
    readLink({
      ...sample,
      vehicle: { ...v, telemetry: { ...telemetry, power_w: 400 } },
    }),
  );
});
test("Graph never pairs independently fresh battery numbers", async (t) => {
  const telemetry = {
    ...sample.vehicle.telemetry,
    current_a: 12,
    voltage_v: 15,
    power_w: null,
  };
  t.mock.method(globalThis, "fetch", async () =>
    reply({ ...sample, vehicle: { ...sample.vehicle, telemetry } }),
  );
  try {
    pair("test");
    await flush();
    assert.equal(usePx4.getState().history.at(-1).powerW, null);
  } finally {
    disconnect();
  }
});
test("No simulated operator identity or placeholder API in shell", () => {
  for (const path of [
    "store/authStore.ts",
    "services/mockData.ts",
    "services/api.ts",
    "pages/login.tsx",
  ])
    assert.equal(
      fs.existsSync(new URL("../src/" + path, import.meta.url)),
      false,
    );
  const shell = fs.readFileSync(
    new URL("../src/components/layout/app-layout.tsx", import.meta.url),
    "utf8",
  );
  assert.match(shell, /Replay/);
  assert.doesNotMatch(shell, /CopilotWidget|RequireAuth/);
});

test("Reject invalid rule evidence before rendering it", () => {
  const v = sample.vehicle;
  assert.throws(() =>
    readLink({
      ...sample,
      vehicle: {
        ...v,
        assessment: { ...v.assessment, evidence: { charge: { value: 99 } } },
      },
    }),
  );
});

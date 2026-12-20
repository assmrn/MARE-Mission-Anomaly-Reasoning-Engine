import { create } from "zustand";

export type Position = {
  lat: number;
  lon: number;
  relative_m: number;
  amsl_m: number;
  speed_ms: number;
  heading_deg: number | null;
};
export type Vehicle = {
  system_id: number;
  heartbeat_age_ms: number;
  armed: boolean;
  flight_mode: string | null;
  position: Position | null;
  fix: number | null;
  satellites: number | null;
  hdop?: number | null;
  cells?: number | null;
  rtt_ms?: number | null;
  loss_pct?: number | null;
  pwm?: Record<string, number>;
  mission?: {
    current: number | null;
    total: number | null;
    reached: number | null;
    wp_dist: number | null;
    eta_s: number | null;
    elapsed_s: number | null;
    progress: number | null;
  };
  telemetry: {
    phase: string;
    rpm?: (number | null)[] | null;
    voltage_v: number | null;
    current_a: number | null;
    remaining_pct: number | null;
    vibration_m_s2: number | null;
    command: number | null;
  };
  assessment: {
    calibration: string;
    coverage: string;
    rules: Record<string, string>;
    unknown_reasons: Record<string, string>;
  };
};
export function canUploadMission(v: Vehicle) {
  return (
    v.armed &&
    v.flight_mode === "Hold" &&
    ["FLIGHT", "HOVER"].includes(v.telemetry.phase) &&
    !!v.position
  );
}

type State = "demo" | "pairing" | "waiting" | "lost" | "error" | "connected";
export type Point = { kind: string; lat: number; lng: number; alt: number };
type Control = {
  enabled: boolean;
  unlocked: boolean;
  gcs_tx?: { count: number; age_ms: number | null; max_gap_ms: number | null };
  active: string | null;
  params: Record<string, number>;
  warnings: string[];
  events: {
    id: number;
    at: string;
    source: string;
    text: string;
    severity: number;
  }[];
  uploaded: Point[] | null;
};
type Extra = {
  control?: Control;
  recording?: { phase: string; v: number; p: number } | null;
};
type Sample = {
  t: number;
  batteryPct: number | null;
  altitudeM: number | null;
  powerW: number | null;
};
type Link = Extra & {
  state: State;
  vehicle: Vehicle | null;
  udp: number;
  reason: string;
  open: boolean;
  history: Sample[];
  operator: boolean;
};
export const initial: Link = {
  control: undefined,
  recording: null,
  operator: false,
  state: "demo",
  vehicle: null,
  udp: 14540,
  reason: "",
  open: false,
  history: [],
};
export const usePx4 = create<Link>(() => initial);
export const labels: Record<State, string> = {
  demo: "Connect PX4",
  pairing: "Pairing…",
  waiting: "Waiting for PX4",
  lost: "PX4 link lost",
  error: "Bridge offline",
  connected: "PX4 connected",
};
export const showConnection = (open = true) => usePx4.setState({ open });
export const localUrl = "http://localhost:8765";
export const hostedUrl =
  "https://assmrn.github.io/MARE-Mission-Anomaly-Reasoning-Engine";
export const local =
  typeof location !== "undefined" &&
  [localUrl, "http://127.0.0.1:8765"].includes(location.origin);
const valid = (x: unknown, min = -Infinity, max = Infinity) =>
  typeof x === "number" && Number.isFinite(x) && x >= min && x <= max;
const optional = (x: unknown, min?: number, max?: number) =>
  x === null || valid(x, min, max);
const strings = (x: unknown) =>
  x &&
  typeof x === "object" &&
  !Array.isArray(x) &&
  Object.values(x).every((s) => typeof s === "string");

export function readLink(input: unknown) {
  const b = input as Extra & {
    version: number;
    state: "connected" | "waiting" | "lost";
    udp_port: number;
    vehicle: Vehicle | null;
  };
  const v = b?.vehicle,
    p = v?.position,
    t = v?.telemetry,
    a = v?.assessment;
  if (
    b?.version !== 1 ||
    !Number.isInteger(b.udp_port) ||
    !valid(b.udp_port, 1, 65535) ||
    !["connected", "waiting", "lost"].includes(b.state) ||
    (b.state !== "connected"
      ? v !== null
      : !v ||
        !Number.isInteger(v.system_id) ||
        !valid(v.system_id, 1, 255) ||
        !valid(v.heartbeat_age_ms, 0, 3000) ||
        typeof v.armed !== "boolean" ||
        !(v.flight_mode === null || typeof v.flight_mode === "string") ||
        !optional(v.fix, 0, 8) ||
        !optional(v.satellites, 0, 254) ||
        !(
          p === null ||
          (p &&
            valid(p.lat, -90, 90) &&
            valid(p.lon, -180, 180) &&
            valid(p.relative_m) &&
            valid(p.amsl_m) &&
            valid(p.speed_ms, 0) &&
            optional(p.heading_deg, 0, 360))
        ) ||
        !t ||
        typeof t.phase !== "string" ||
        !optional(t.remaining_pct, 0, 100) ||
        !optional(t.voltage_v, 0) ||
        !optional(t.current_a, 0) ||
        !optional(t.vibration_m_s2, 0) ||
        !optional(t.command, 0, 1) ||
        !a ||
        typeof a.coverage !== "string" ||
        typeof a.calibration !== "string" ||
        !strings(a.rules) ||
        !strings(a.unknown_reasons))
  )
    throw Error("Invalid or stale PX4 response. Use the latest MARE bridge.");
  return {
    control: b.control,
    recording: b.recording,
    state: b.state,
    vehicle: b.vehicle,
    udp: b.udp_port,
    reason: "",
  };
}

// Only one polling loop across the shell, map, dashboard and telemetry page.
// The session stays in this closure and is never saved in storage, URLs or logs.
let stop = () => {};
export function disconnect() {
  void lock();
  stop();
  stop = () => {};
  usePx4.setState(initial);
}
export function pair(key: string) {
  stop();
  reader = key;
  const target = local ? "/v1/px4" : localUrl + "/v1/px4";
  let cancelled = false,
    pending: AbortController | undefined,
    next: ReturnType<typeof setTimeout> | undefined;
  let expiry: ReturnType<typeof setTimeout> | undefined;
  stop = () => {
    cancelled = true;
    pending?.abort();
    clearTimeout(next);
    clearTimeout(expiry);
  };
  usePx4.setState({ state: "pairing", vehicle: null, history: [], reason: "" });
  const drop = (reason: string) => {
    clearOperator();
    usePx4.setState({ state: "error", vehicle: null, history: [], reason });
  };
  const poll = async () => {
    const abort = (pending = new AbortController());
    const began = performance.now();
    const timeout = setTimeout(() => abort.abort(), 1800);
    let retry = 500;
    try {
      const res = await fetch(target, {
        headers: { "X-Mare-Session": key },
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
        referrerPolicy: "no-referrer",
        signal: abort.signal,
      });
      if (cancelled) return;
      if (res.status === 401 || res.status === 403) {
        clearTimeout(expiry);
        drop(
          local
            ? "Session expired. Reload this page."
            : "Pairing code rejected. Copy the current code from the bridge terminal.",
        );
        return;
      }
      if (!res.ok)
        throw Error("The local bridge returned HTTP " + res.status + ".");
      const link = readLink(await res.json());
      if (cancelled) return;
      clearTimeout(expiry);
      expiry = undefined;
      const v = link.vehicle;
      if (v) {
        const remain = 3000 - v.heartbeat_age_ms - (performance.now() - began);
        if (remain <= 0)
          throw Error("Heartbeat expired. Waiting for fresh telemetry.");
        expiry = setTimeout(() => {
          if (!cancelled) {
            expiry = undefined;
            clearOperator();
            usePx4.setState({ state: "lost", vehicle: null, history: [] });
          }
        }, remain);
      }
      if (!v || (!link.control?.unlocked && performance.now() - since > 1500))
        clearOperator();
      usePx4.setState((s) => ({
        ...link,
        history: v
          ? [
              ...s.history.slice(-59),
              {
                t: performance.now(),
                powerW:
                  v.telemetry.voltage_v != null && v.telemetry.current_a != null
                    ? v.telemetry.voltage_v * v.telemetry.current_a
                    : null,
                batteryPct: v.telemetry.remaining_pct,
                altitudeM: v.position?.relative_m ?? null,
              },
            ]
          : [],
      }));
    } catch (e) {
      if (cancelled) return;
      // One failed HTTP poll is not proof of PX4 loss. Preserve the original
      // freshness deadline, blank all live readings and retry promptly.
      if (
        expiry !== undefined &&
        (abort.signal.aborted || e instanceof TypeError)
      ) {
        usePx4.setState({
          state: "error",
          vehicle: null,
          history: [],
          reason: "Telemetry interrupted. Retrying the local bridge…",
        });
        retry = 200;
      } else {
        clearTimeout(expiry);
        retry = 1800;
        drop(
          e instanceof Error &&
            !(e instanceof TypeError) &&
            !abort.signal.aborted
            ? e.message
            : "Cannot reach the bridge. Check the WSL terminal or open the local console directly.",
        );
      }
    } finally {
      clearTimeout(timeout);
    }
    if (!cancelled) next = setTimeout(poll, retry);
  };
  void poll();
}

export function startLocal() {
  if (!local) return;
  const token = document.querySelector<HTMLMetaElement>(
    "meta[name=mare-session]",
  );
  if (token?.content) {
    pair(token.content);
    token.remove();
  }
}

// Only the local console can hold a control credential. Never persist or transmit it to a paired site.
let reader = "",
  bearer = "",
  lease = "",
  since = -Infinity;
let pulse: ReturnType<typeof setInterval> | undefined;
function clearOperator() {
  clearInterval(pulse);
  bearer = lease = "";
  if (usePx4.getState().operator) usePx4.setState({ operator: false });
}
async function request(
  path: string,
  payload: object,
  credentials: Record<string, string>,
  timeout = 30000,
) {
  if (!local) throw Error("Open the local SITL console.");
  const res = await fetch(path, {
    method: "POST",
    redirect: "error",
    credentials: "omit",
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...credentials },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(timeout),
  });
  const result = await res.json();
  if (!res.ok) throw Error(result.detail || "Request rejected");
  return result;
}
export function command(action: string, payload: object = {}) {
  if (!lease || !bearer)
    return Promise.reject(Error("Unlock the local operator session first."));
  return request(
    "/v1/control/" + action,
    payload,
    { Authorization: "Bearer " + bearer, "X-Mare-Lease": lease },
    action === "pulse" ? 2400 : 30000,
  );
}
export async function unlock(secret: string) {
  const token = secret.trim();
  const result = await request(
    "/v1/control/unlock",
    { sitl: true },
    { Authorization: "Bearer " + token },
    4000,
  );
  bearer = token;
  lease = result.lease;
  since = performance.now();
  usePx4.setState({ operator: true });
  const current = lease;
  pulse = setInterval(() => {
    // Retry only a transport hiccup on the next normal pulse. The bridge
    // enforces expiry. A rejection or a stale PX4 sample locks immediately.
    void command("pulse").catch((err: unknown) => {
      if (current !== lease) return;
      if (
        err instanceof TypeError ||
        (err instanceof DOMException && err.name === "TimeoutError")
      )
        return;
      clearOperator();
    });
  }, 2000);
}
export async function lock() {
  const pending = lease ? command("lock") : null;
  clearOperator();
  if (pending)
    await pending.catch(() => {
      /* Server-side lease expires independently. */
    });
}
if (local)
  window.addEventListener("pagehide", () => {
    void lock();
  });
export const calibrate = (payload: object) =>
  request("/v1/calibrate", payload, { "X-Mare-Session": reader });

// Interpolate only bounded, interior chart gaps. Never feed these values into diagnostics.
export function chart(samples: Sample[], field: Exclude<keyof Sample, "t">) {
  const result = samples.map((x) => ({ ...x }));
  let prev = -1;
  samples.forEach((x, i) => {
    if (x[field] == null) return;
    if (prev >= 0 && prev < i - 1) {
      const left = samples[prev],
        duration = x.t - left.t;
      if (duration > 0 && duration <= 2000)
        for (let k = prev + 1; k < i; k++) {
          result[k][field] =
            left[field]! +
            ((x[field]! - left[field]!) * (samples[k].t - left.t)) / duration;
        }
    }
    prev = i;
  });
  return result;
}

export async function localRead<T>(
  route: "weather" | "archive" | "camera/status",
): Promise<T> {
  if (!local || !reader) throw Error("Local viewer session required");
  const result = await fetch("/api/" + route, {
    headers: { "X-Mare-Session": reader },
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(9500),
  });
  if (!result.ok) throw Error("Local service unavailable");
  return result.json();
}
export function askCopilot(
  question: string,
): Promise<{ answer: string; source: string }> {
  return request(
    "/api/copilot/chat",
    { question },
    { "X-Mare-Session": reader },
    23000,
  );
}

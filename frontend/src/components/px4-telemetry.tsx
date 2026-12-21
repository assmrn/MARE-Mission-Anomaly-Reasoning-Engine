import { duration } from "@/lib/utils";
import { Calibration } from "@/components/sitl-controls";
import { usePx4, labels, chart } from "@/services/px4";
import {
  Card,
  CardHeader,
  CardContent,
  CardTitle,
  CardDescription,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";

import { MissionMap } from "@/components/map/mission-map";
import { BatteryMedium, ArrowUpFromLine, Gauge, Radio } from "lucide-react";
import { AreaChart, Area, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import type { ReactNode } from "react";

const fmt = (n: number | null | undefined, unit = "", precision = 1) =>
  n == null ? "—" : n.toFixed(precision) + unit;
const fixes = [
  "No GPS",
  "No fix",
  "2D",
  "3D",
  "DGPS",
  "RTK float",
  "RTK fixed",
  "Static",
  "PPP",
];

function Rows({
  title,
  rows,
  children,
}: {
  title: string;
  rows: [string, string][];
  children?: ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        {rows.map(([key, value]) => (
          <div
            key={key}
            className="flex justify-between gap-2 py-1.5 text-xs tabular-nums"
          >
            <span className="text-muted-foreground">{key}</span>
            <span>{value}</span>
          </div>
        ))}
        {children}
      </CardContent>
    </Card>
  );
}
function Trace({
  field,
  unit,
}: {
  field: "altitudeM" | "batteryPct" | "powerW";
  unit: string;
}) {
  const data = chart(
    usePx4((s) => s.history),
    field,
  );
  if (!data.some((x) => x[field] != null)) return null;
  return (
    <div className="mt-3 h-20">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data}>
          <YAxis hide domain={["dataMin - 2", "dataMax + 2"]} />
          <Tooltip
            labelFormatter={() => ""}
            contentStyle={{
              background: "hsl(var(--card))",
              borderRadius: 8,
              fontSize: 11,
            }}
          />
          <Area
            name={
              field === "batteryPct"
                ? "Charge"
                : field === "powerW"
                  ? "Power"
                  : "Relative altitude"
            }
            dataKey={field}
            unit={unit}
            stroke={field === "batteryPct" ? "#10b981" : "#5482ef"}
            fillOpacity={0.15}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
function Rules() {
  const a = usePx4((s) => s.vehicle?.assessment);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>MARE diagnostics</CardTitle>
          <CardDescription>
            {a?.calibration ?? "Awaiting PX4 data"}
          </CardDescription>
        </div>
        <Badge variant="outline">{a?.coverage ?? "0/5"} evaluated</Badge>
      </CardHeader>
      <CardContent>
        <Calibration />
        {["charge", "power", "sag", "propulsion", "vibration"].map((k) => {
          const state = a?.rules[k] ?? "UNKNOWN";
          return (
            <div
              key={k}
              className="py-2.5 border-b border-border last:border-none"
            >
              <div className="flex items-center justify-between text-xs">
                <span className="capitalize">
                  {k === "sag" ? "Voltage sag" : k}
                </span>
                <Badge
                  variant={
                    state === "IN_RANGE"
                      ? "success"
                      : state === "ALERT"
                        ? "destructive"
                        : "outline"
                  }
                >
                  {state.replace("_", " ")}
                </Badge>
              </div>
              <p className="text-[11px] text-muted-foreground mt-1">
                {a?.unknown_reasons[k] ??
                  a?.evidence?.[k] ??
                  (k === "charge" && a
                    ? "Advisory limit at 25% remaining."
                    : "")}
              </p>
            </div>
          );
        })}
        <p className="text-xs text-muted-foreground mt-3">
          Advisory only. Missing or stale data cannot establish flight safety.
        </p>
      </CardContent>
    </Card>
  );
}

export function Px4Telemetry({ dashboard = false }: { dashboard?: boolean }) {
  const { state, vehicle: v, udp, operator } = usePx4();
  const t = v?.telemetry,
    p = v?.position;
  const kpis = [
    {
      title: "Battery",
      icon: BatteryMedium,
      value: fmt(t?.remaining_pct, "%", 0),
      note: fmt(t?.voltage_v, " V", 2),
    },
    {
      title: "Relative altitude",
      icon: ArrowUpFromLine,
      value: fmt(p?.relative_m, " m"),
      note: "Above home",
    },
    {
      title: "Ground speed",
      icon: Gauge,
      value: fmt(p?.speed_ms, " m/s"),
      note: "Horizontal",
    },
    {
      title: "Flight mode",
      icon: Radio,
      value: v?.flight_mode ?? "—",
      note: v ? (v.armed ? "Armed" : "Disarmed") : "Unknown",
    },
  ];
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">
            {dashboard ? "PX4 Dashboard" : "PX4 Telemetry"}
          </h1>
          <p className="text-xs text-muted-foreground">
            SITL · UDP {udp} · {v ? "System " + v.system_id : labels[state]} ·{" "}
            {operator ? "SITL control" : "Read-only"}
          </p>
        </div>
        <Badge variant={v ? "success" : "warning"} dot>
          {v ? "Heartbeat " + v.heartbeat_age_ms + " ms ago" : labels[state]}
        </Badge>
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {kpis.map(({ title, value, note, icon: Icon }) => (
          <Card key={title}>
            <CardContent className="pt-4">
              <div className="flex justify-between items-center text-muted-foreground uppercase tracking-wide text-[11px]">
                {title}
                <Icon className="size-4 text-primary" />
              </div>
              <div className="font-semibold text-xl tabular-nums mt-1">
                {value}
              </div>
              <div className="text-xs text-muted-foreground">{note}</div>
            </CardContent>
          </Card>
        ))}
      </div>
      {dashboard && <Anomaly />}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {dashboard ? (
          <div className="xl:col-span-2">
            <MissionMap />
          </div>
        ) : (
          <>
            <Rows
              title="Battery and power"
              rows={[
                ["Remaining", fmt(t?.remaining_pct, "%", 0)],
                ["Voltage", fmt(t?.voltage_v, " V", 2)],
                ["Battery cells", fmt(v?.cells, "", 0)],
                ["Current", fmt(t?.current_a, " A", 2)],
                ["Power", fmt(t?.power_w, " W")],
                [
                  "Throttle",
                  t?.command != null ? fmt(t.command * 100, "%", 0) : "—",
                ],
                ["Accelerometer vibration", fmt(t?.vibration_m_s2, " m/s²", 4)],
                ["Gyro vibration", fmt(t?.gyro_vibration_rad_s, " rad/s", 5)],
                [
                  "Delta-angle coning",
                  t?.coning_rad2 == null
                    ? "—"
                    : t.coning_rad2.toExponential(3) + " rad²",
                ],
              ]}
            >
              <Trace field="batteryPct" unit="%" />
              <Trace field="powerW" unit=" W" />
            </Rows>
            <Rows
              title="Navigation"
              rows={[
                ["Latitude", fmt(p?.lat, "°", 6)],
                ["Longitude", fmt(p?.lon, "°", 6)],
                ["Above mean sea level", fmt(p?.amsl_m, " m")],
                ["Heading", fmt(p?.heading_deg, "°")],
                ["Satellites visible", fmt(v?.satellites, "", 0)],
                ["GPS fix", v?.fix != null ? fixes[v.fix] : "—"],
                ["HDOP", fmt(v?.hdop, "", 2)],
                ["Ground speed", fmt(p?.speed_ms, " m/s", 2)],
                ["Phase", t?.phase ?? "—"],
              ]}
            >
              <Trace field="altitudeM" unit=" m" />
            </Rows>
            <Rows
              title="Communication"
              rows={[
                ["Link", "UDP SITL · " + udp],
                ["System", fmt(v?.system_id, "", 0)],
                ["Heartbeat age", fmt(v?.heartbeat_age_ms, " ms", 0)],
                ["Ping · round trip", fmt(v?.rtt_ms, " ms", 2)],
                ["Sequence loss · 10 s", fmt(v?.loss_pct, "%", 2)],
              ]}
            >
              <p className="text-xs text-muted-foreground mt-2">
                Only matching PX4 ping replies count. Missing replies leave
                latency unknown.
              </p>
            </Rows>
            <Motors />
          </>
        )}
        <Rules />
        <Timeline />
        {dashboard && <Alerts />}
      </div>
      <p className="text-xs text-muted-foreground">
        — means unavailable. Only current PX4 readings appear in this view.
      </p>
    </div>
  );
}

function Motors() {
  const v = usePx4((s) => s.vehicle);
  const pwm = v?.pwm ?? {},
    rpm = v?.telemetry.rpm;
  const channels = Object.keys(pwm).sort((a, b) =>
    a.localeCompare(b, "en", { numeric: true }),
  );
  return (
    <Card>
      <CardHeader>
        <CardTitle>Motor outputs</CardTitle>
        <Badge variant="outline">PWM · ESC</Badge>
      </CardHeader>
      <CardContent className="text-xs">
        {channels.length ? (
          <table className="w-full tabular-nums text-left">
            <thead className="text-muted-foreground">
              <tr>
                <th>Servo port : channel</th>
                <th>PWM</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((i) => (
                <tr key={i} className="border-b">
                  <td className="py-2">{i}</td>
                  <td>{fmt(pwm[i], " µs", 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>PWM unavailable</p>
        )}
        <p className="mt-3 text-muted-foreground">
          {rpm?.length
            ? rpm.map((value, index) => (
                <span className="block" key={index}>
                  ESC {index + 1} · {fmt(value, " rpm", 0)}
                </span>
              ))
            : "ESC RPM unavailable"}
          PWM mapping is unverified. Collective throttle residuals cannot
          isolate a motor fault.
        </p>
      </CardContent>
    </Card>
  );
}

function Timeline() {
  const m = usePx4((s) => s.vehicle?.mission);
  const history = usePx4((s) => s.control?.events);
  const events = history
    ?.filter(
      (e) =>
        e.source === "Mission" ||
        (e.source === "Audit" &&
          e.text.includes("CONFIRMED") &&
          !e.text.includes("UNCONFIRMED")),
    )
    .slice(-4)
    .reverse();
  return (
    <Rows
      title="Mission timeline"
      rows={[
        [
          "Current waypoint",
          m?.current == null
            ? "—"
            : String(m.current + 1) + (m.total ? " / " + m.total : ""),
        ],
        ["Last reached", m?.reached == null ? "—" : String(m.reached + 1)],
        ["Distance to waypoint", fmt(m?.wp_dist, " m", 0)],
        ["Elapsed flight time", duration(m?.elapsed_s)],
        ["ETA to waypoint · estimate", duration(m?.eta_s)],
        ["Mission progress", fmt(m?.progress, "%", 0)],
      ]}
    >
      {m?.progress != null && (
        <progress
          className="w-full accent-primary h-2"
          value={m.progress}
          max={100}
        />
      )}
      <ul className="mt-2 text-xs space-y-2">
        {events?.map((e) => (
          <li key={e.id}>
            <span className="text-muted-foreground">
              {new Date(e.at).toLocaleTimeString()}
            </span>{" "}
            {e.source === "Audit" ? e.text.split(" · ")[1] : e.text}
          </li>
        ))}
      </ul>
    </Rows>
  );
}

function Alerts() {
  const { state, control } = usePx4();
  const alerts = control?.events
    .filter(
      (e) =>
        e.source === "PX4" || e.source === "Diagnostics" || e.severity <= 4,
    )
    .slice(-10)
    .reverse();
  return (
    <Card className="xl:col-span-2">
      <CardHeader>
        <CardTitle>Mission alerts</CardTitle>
        <Badge variant="outline">Live log</Badge>
      </CardHeader>
      <CardContent className="max-h-80 overflow-auto text-xs">
        {["lost", "error"].includes(state) && (
          <p role="alert" className="text-red-400">
            Telemetry lost. Verify the vehicle independently.
          </p>
        )}
        {!alerts?.length && (
          <p className="text-muted-foreground">No events received yet.</p>
        )}
        {alerts?.map((e) => (
          <div key={e.id} className="flex gap-3 py-2 border-b">
            <time className="text-muted-foreground shrink-0">
              {new Date(e.at).toLocaleTimeString()}
            </time>
            <span className={e.severity <= 4 ? "text-warning" : ""}>
              {e.source} · {e.text}
            </span>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function Anomaly() {
  const { vehicle: v, state, control } = usePx4();
  const active = Object.entries(v?.assessment.rules ?? {})
    .filter(([, s]) => s === "ALERT")
    .map(([name]) => name);
  const warning = control?.events
    .slice()
    .reverse()
    .find(
      (e) =>
        e.source === "PX4" &&
        e.severity <= 4 &&
        Date.now() - Date.parse(e.at) < 15000,
    );
  const title = !v
    ? labels[state]
    : active.length
      ? "Active rule alerts · " + active.join(", ")
      : warning
        ? warning.text
        : "No active alert in evaluated channels";
  return (
    <section className="flex items-center justify-between gap-3 rounded-xl border border-border bg-card p-4">
      <div>
        <p className="text-xs uppercase tracking-wide text-muted-foreground">
          Top anomaly · MARE rules
        </p>
        <p
          className={
            active.length || warning || !v
              ? "text-warning mt-1 font-medium"
              : "mt-1 font-medium"
          }
        >
          {title}
        </p>
        <p className="mt-1 text-xs text-muted-foreground">
          {v?.assessment.coverage ?? "0/5"} evaluated · Unobserved channels
          remain unknown
        </p>
      </div>
      <a className="text-xs text-primary underline" href="#/copilot">
        Explain in AI Copilot
      </a>
    </section>
  );
}

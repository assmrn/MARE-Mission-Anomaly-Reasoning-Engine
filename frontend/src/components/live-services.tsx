import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AreaChart,
  Area,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  CartesianGrid,
} from "recharts";
import {
  Activity,
  CloudSun,
  Wind,
  Radio,
  Camera,
  Mountain,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { askCopilot, local, localRead, localUrl, usePx4 } from "@/services/px4";
import { duration } from "@/components/px4-telemetry";

type Conditions = {
  time: string;
  temperature: number;
  wind: number;
  gust: number;
  rain: number;
  code: number;
};
type Forecast = {
  error?: string;
  current?: Conditions;
  badge?: string;
  hours?: Conditions[];
};
type Flights = {
  records: {
    id: string;
    name: string;
    date: string;
    operator: string;
    outcome: string;
    distance_m: number;
    duration_s: number;
    anomalies: number;
  }[];
};
type CameraInfo = {
  available: Record<string, boolean>;
  topics: Record<string, string>;
  error?: string;
};
const titles: Record<string, string> = {
  "/cameras": "Camera Streams",
  "/archive": "Mission Archive",
  "/copilot": "AI Copilot",
  "/weather": "Weather Intelligence",
};

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="text-sm">{children}</CardContent>
    </Card>
  );
}
function Stat({
  label,
  value,
  icon,
}: {
  label: string;
  value: string;
  icon: ReactNode;
}) {
  return (
    <Card>
      <CardContent className="pt-4">
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          {label}
          {icon}
        </div>
        <p className="mt-2 text-base font-semibold tabular-nums break-words">
          {value}
        </p>
      </CardContent>
    </Card>
  );
}
function useWeather() {
  const v = usePx4((s) => s.vehicle);
  const pos = v?.position;
  return useQuery({
    queryKey: [
      "live.weather",
      v?.system_id,
      pos?.lat.toFixed(2),
      pos?.lon.toFixed(2),
    ],
    queryFn: () => localRead<Forecast>("weather"),
    staleTime: 40000,
    refetchInterval: 60000,
    retry: false,
    enabled: !!v,
  });
}
function Weather() {
  const { data, isPending } = useWeather();
  const w = data?.current;
  if (!w)
    return (
      <Panel title="Local forecast">
        {data?.error ??
          (isPending
            ? "Retrieving Open-Meteo weather…"
            : "Weather unavailable. No assessment.")}
      </Panel>
    );
  return (
    <div className="space-y-4">
      <Panel title="Flight conditions">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Badge
            variant={
              data.badge === "High weather risk"
                ? "destructive"
                : data.badge === "Caution"
                  ? "warning"
                  : "success"
            }
          >
            {data.badge}
          </Badge>
          <span className="text-xs text-muted-foreground">
            Weather screen only · {w.time.replace("T", " ")} UTC
          </span>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          Simulation thresholds only. Caution at 7 m/s wind or gusts, rain or
          low-visibility weather codes. High weather risk at 12 m/s, 1 mm precipitation or
          thunderstorms. This does not authorize flight.
        </p>
      </Panel>
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <Stat
          label="Temperature"
          value={w.temperature + " °C"}
          icon={<CloudSun size={17} />}
        />
        <Stat
          label="10 m wind"
          value={w.wind + " m/s"}
          icon={<Wind size={17} />}
        />
        <Stat
          label="Gust"
          value={w.gust + " m/s"}
          icon={<Activity size={17} />}
        />
        <Stat
          label="Precipitation"
          value={w.rain + " mm"}
          icon={<CloudSun size={17} />}
        />
      </div>
      <Panel title="Next 8 hours · UTC">
        <div className="mt-3 flex gap-5 text-xs">
          <span className="text-blue-400">Wind · m/s</span>
          <span className="text-amber-400">Gust · m/s</span>
        </div>
        <div className="h-60 mt-4">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={data.hours}>
              <CartesianGrid
                strokeDasharray="3 6"
                opacity={0.17}
                vertical={false}
              />
              <XAxis
                dataKey="time"
                fontSize={11}
                tickFormatter={(v) => v.slice(11)}
              />
              <YAxis width={30} fontSize={11} />
              <Tooltip
                contentStyle={{
                  background: "hsl(var(--card))",
                  borderRadius: 10,
                  fontSize: 12,
                }}
              />
              <Area
                name="Gust"
                type="linear"
                dataKey="gust"
                stroke="#e7a83a"
                fill="#e7a83a"
                fillOpacity={0.08}
                unit=" m/s"
                isAnimationActive={false}
              />
              <Area
                name="Wind"
                type="linear"
                dataKey="wind"
                stroke="#5482ef"
                fill="#5482ef"
                fillOpacity={0.2}
                unit=" m/s"
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </Panel>
      <p className="text-xs text-muted-foreground">
        Forecast by{" "}
        <a
          className="underline"
          href="https://open-meteo.com/"
          target="_blank"
          rel="noreferrer"
        >
          Open-Meteo
        </a>{" "}
        · rounded GPS location · 8-minute cache. Gazebo wind may differ.
      </p>
    </div>
  );
}

function Copilot() {
  const v = usePx4((s) => s.vehicle);
  const { data: weather } = useWeather();
  const [history, setHistory] = useState<
    { question: string; answer: string; source: string }[]
  >([]);
  const [question, setQuestion] = useState(""),
    [pending, setPending] = useState(false);
  const alerts = Object.entries(v?.assessment.rules ?? {})
    .filter(([, s]) => s === "ALERT")
    .map(([k]) => k);
  const level = v?.telemetry.remaining_pct;
  return (
    <div className="space-y-4">
      <h2 className="text-sm font-medium">Mission context</h2>
      <div className="grid gap-3 md:grid-cols-3">
        <Stat
          label="Battery"
          value={level == null ? "Unknown" : level + "%"}
          icon={<Radio size={17} />}
        />
        <Stat
          label={
            "Active anomalies · " +
            (v?.assessment.coverage ?? "0/5") +
            " evaluated"
          }
          value={alerts.join(", ") || "None observed"}
          icon={<Activity size={17} />}
        />
        <Stat
          label="Weather"
          value={
            weather?.current
              ? weather.badge + " · " + weather.current.wind + " m/s"
              : "Unavailable"
          }
          icon={<CloudSun size={17} />}
        />
      </div>
      <Panel title="Explain current telemetry">
        <div className="min-h-36 space-y-3 py-3">
          {!history.length && (
            <p className="text-muted-foreground text-sm">
              Ask about a warning, a missing sensor or current conditions.
              Answers cannot send flight commands.
            </p>
          )}
          {history.map((h, i) => (
            <div key={i} className="space-y-2 border-b pb-3">
              <p className="font-medium">{h.question}</p>
              <Badge variant="outline">{h.source}</Badge>
              <p className="whitespace-pre-wrap leading-relaxed break-words">
                {h.answer}
              </p>
            </div>
          ))}
        </div>
        <form
          className="flex gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            const q = question.trim();
            if (pending || !q) return;
            setPending(true);
            setQuestion("");
            try {
              const a = await askCopilot(q);
              setHistory((old) => [...old.slice(-9), { question: q, ...a }]);
            } catch {
              setHistory((old) => [
                ...old.slice(-9),
                {
                  question: q,
                  source: "Unavailable",
                  answer: "No current response. Verify the local bridge.",
                },
              ]);
            } finally {
              setPending(false);
            }
          }}
        >
          <Input
            aria-label="Question"
            maxLength={1000}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="What should I check in this flight?"
          />
          <Button disabled={pending || !question.trim()}>
            {pending ? "Checking…" : "Ask"}
          </Button>
        </form>
        <p className="mt-3 text-xs text-muted-foreground">
          Uses local rules unless Gemini is configured on the bridge. With
          Gemini enabled, your question and selected telemetry and log context
          go to Google.
        </p>
      </Panel>
    </div>
  );
}
function Cameras() {
  const { data } = useQuery({
    queryKey: ["live.camera"],
    queryFn: () => localRead<CameraInfo>("camera/status"),
    refetchInterval: 2000,
    retry: false,
    gcTime: 0,
  });
  return (
    <div className="space-y-3">
      <div className="grid gap-4 lg:grid-cols-2">
        {["rgb", "depth"].map((k) => (
          <Panel
            title={k === "rgb" ? "RGB · color" : "Depth · near to far"}
            key={k}
          >
            <div className="aspect-video overflow-hidden rounded-lg bg-black/70 flex flex-col gap-3 items-center justify-center text-slate-300">
              {data?.available[k] ? (
                <img
                  className="object-contain w-full h-full"
                  alt={k + " Gazebo stream"}
                  src={"/api/camera/" + k + ".mjpeg"}
                />
              ) : (
                <>
                  <Camera size={26} />
                  <span>{data ? "No current frame" : "Connecting…"}</span>
                </>
              )}
            </div>
            <p className="break-all text-xs text-muted-foreground mt-3">
              {data?.topics[k] ?? "Waiting for Gazebo transport"}
            </p>
          </Panel>
        ))}
      </div>
      <Panel title="Thermal">
        <Badge variant="outline">Not Available</Badge>
      </Panel>
      <p className="text-xs text-muted-foreground">
        {data?.error ??
          "Depth is grayscale. Lighter pixels are nearer. Black indicates no valid range. Use gz_x500_depth for image topics."}
      </p>
    </div>
  );
}

function Archive() {
  const { data, isPending } = useQuery({
    queryKey: ["live.archive"],
    queryFn: () => localRead<Flights>("archive"),
    refetchInterval: 5000,
    retry: false,
    gcTime: 0,
  });
  return (
    <Panel title="Recorded SITL flights">
      {!data?.records.length ? (
        <p className="text-muted-foreground py-6">
          {isPending
            ? "Reading local archive…"
            : data
              ? "No recorded flights yet. Finish a flight to add the first record."
              : "Archive unavailable."}
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[770px] text-left text-xs tabular-nums">
            <thead>
              <tr className="border-b text-muted-foreground">
                {[
                  "Mission",
                  "Date",
                  "Duration",
                  "Distance",
                  "Anomalies",
                  "Operator",
                  "Outcome",
                ].map((h) => (
                  <th key={h} className="py-3 pr-4">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.records.map((r) => (
                <tr className="border-b" key={r.id}>
                  <td className="py-4 font-semibold">{r.name}</td>
                  <td>{new Date(r.date).toLocaleString()}</td>
                  <td>{duration(r.duration_s)}</td>
                  <td>{r.distance_m} m</td>
                  <td>{r.anomalies}</td>
                  <td>{r.operator}</td>
                  <td>
                    <Badge variant="outline">{r.outcome}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

export function LiveService({ path }: { path: string }) {
  const connected = usePx4((s) => s.state === "connected");
  return (
    <section className="space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-semibold">
          {titles[path] ?? "Mission Ops"}
        </h1>
        <Badge variant="outline">
          <Mountain className="size-3 mr-1" />
          PX4 SITL
        </Badge>
      </header>
      {!local ? (
        <Panel title="Local service">
          Open the{" "}
          <a className="underline text-primary" href={localUrl}>
            local console
          </a>{" "}
          for this service. Public pairing grants read-only telemetry access.
        </Panel>
      ) : path === "/archive" ? (
        <Archive />
      ) : !connected ? (
        <Panel title="Live link required">
          Waiting for a valid PX4 heartbeat.
        </Panel>
      ) : path === "/weather" ? (
        <Weather />
      ) : path === "/cameras" ? (
        <Cameras />
      ) : path === "/copilot" ? (
        <Copilot />
      ) : null}
    </section>
  );
}

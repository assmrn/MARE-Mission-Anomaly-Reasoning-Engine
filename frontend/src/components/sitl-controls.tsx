import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
  DialogHeader,
} from "@/components/ui/dialog";
import {
  usePx4,
  command,
  unlock,
  lock,
  calibrate,
  canUploadMission,
  local,
} from "@/services/px4";
import { useMissionStore } from "@/store/missionStore";

function failure(err: unknown) {
  toast.error(err instanceof Error ? err.message : "No response. Verify PX4.", {
    duration: 9000,
  });
}
async function fly(action: string, payload: object = {}) {
  try {
    const r = await command(action, payload);
    toast.success(
      action + " · " + r.ack + " · confirmed " + String(r.confirmed),
    );
  } catch (err) {
    failure(err);
  }
}

export function Unlock() {
  const { control, operator, vehicle } = usePx4();
  const [secret, set] = useState("");
  const [sitl, check] = useState(false);
  return (
    <section className="rounded-xl border bg-card p-4 space-y-3 text-xs">
      <h2 className="font-semibold text-sm">Local flight control</h2>
      {!local || !control?.enabled ? (
        <p>
          Read-only. Start <code>python3 mare-px4.zip --enable-control</code>{" "}
          alongside SITL, then open the local console at localhost:8765.
        </p>
      ) : operator ? (
        <Button size="sm" onClick={() => void lock()}>
          Lock and stop GCS heartbeat
        </Button>
      ) : (
        <form
          className="space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!sitl || !vehicle) return;
            const value = secret;
            set("");
            try {
              await unlock(value);
              toast.success("SITL control unlocked");
            } catch (err) {
              failure(err);
            }
          }}
        >
          <p>
            Use the private control token from the bridge terminal. The pairing
            code only grants read access. Closing this tab stops the GCS
            heartbeat after the operator lease expires.
          </p>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={sitl}
              onChange={(e) => check(e.target.checked)}
            />
            I verified that system {vehicle?.system_id ?? "—"} is isolated PX4
            SITL. Unlock flight commands.
          </label>
          <div className="flex gap-2">
            <Input
              type="password"
              aria-label="Private control token"
              autoComplete="off"
              placeholder="Private control token"
              value={secret}
              onChange={(e) => set(e.target.value)}
            />
            <Button
              disabled={!vehicle || !secret || !sitl || control.unlocked}
              type="submit"
            >
              Unlock
            </Button>
          </div>
          {control.unlocked && <p>Another operator session is active.</p>}
        </form>
      )}
    </section>
  );
}

function Kill() {
  const [open, show] = useState(false);
  const [challenge, set] = useState("");
  const [phrase, type] = useState("");
  const [busy, wait] = useState(false);
  function close() {
    show(false);
    set("");
    type("");
  }
  return (
    <>
      <Button
        size="sm"
        variant="destructive"
        onClick={() => {
          set("");
          type("");
          show(true);
        }}
      >
        Motor kill…
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!next) close();
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Emergency force-disarm</DialogTitle>
            <DialogDescription>
              This stops all motors immediately. In flight the aircraft will
              crash. Use Hold or Land to keep the motors running.
            </DialogDescription>
          </DialogHeader>
          {!challenge ? (
            <Button
              variant="destructive"
              disabled={busy}
              onClick={async () => {
                wait(true);
                try {
                  set(
                    (await command("prepare-kill", { accept_crash: true }))
                      .challenge,
                  );
                } catch (e) {
                  failure(e);
                  close();
                } finally {
                  wait(false);
                }
              }}
            >
              I understand the crash risk
            </Button>
          ) : (
            <>
              <label className="text-sm">
                Type KILL MOTORS within 15 seconds
                <Input
                  autoComplete="off"
                  value={phrase}
                  onChange={(e) => type(e.target.value)}
                />
              </label>
              <Button
                variant="destructive"
                disabled={phrase !== "KILL MOTORS"}
                onClick={() => {
                  close();
                  void fly("kill", { challenge, phrase });
                }}
              >
                Force-disarm now
              </Button>
            </>
          )}
          <Button variant="outline" onClick={close}>
            Cancel
          </Button>
        </DialogContent>
      </Dialog>
    </>
  );
}

export function OverrideBar() {
  const { operator, control, state, vehicle } = usePx4();
  const seen = useRef(0);
  useEffect(() => {
    const events = control?.events ?? [];
    for (const e of events) {
      if (e.id <= seen.current) continue;
      seen.current = e.id;
      if (
        (e.source === "PX4" ||
          (e.source === "Diagnostics" && e.severity <= 4)) &&
        Date.now() - Date.parse(e.at) < 15000
      ) {
        if (e.severity <= 4)
          toast.error(e.source + " · " + e.text, { duration: 8000 });
        else toast("PX4 · " + e.text);
      }
    }
  }, [control]);
  const lost = state === "lost" || state === "error";
  const warnings = control?.warnings ?? [];
  return (
    <div className="shrink-0 text-xs">
      {lost && (
        <p role="alert" className="bg-red-950 text-red-100 p-2">
          Telemetry unavailable. Override unavailable. Check PX4 independently.
          Autonomous flight may continue.
        </p>
      )}
      {warnings.length > 0 && (
        <div
          role="alert"
          className="bg-amber-950 text-amber-100 px-4 py-2 max-h-20 overflow-auto"
        >
          {warnings.join(" · ")}
        </div>
      )}
      {local && control?.enabled && (
        <div className="flex gap-2 flex-wrap items-center px-4 py-2 border-b bg-card">
          {operator ? (
            <>
              <strong className="text-red-400">Emergency override</strong>
              {["Hold", "Land", "RTL"].map((label) => (
                <Button
                  key={label}
                  size="sm"
                  variant="outline"
                  disabled={!vehicle}
                  onClick={() => void fly("emergency-" + label.toLowerCase())}
                >
                  Emergency {label}
                </Button>
              ))}
              {vehicle && <Kill />}
              <span role="status">
                {vehicle?.flight_mode} ·{" "}
                {control.active
                  ? "Waiting for " + control.active
                  : "Control unlocked"}
              </span>
              {control.gcs_tx && (
                <span
                  className="text-muted-foreground tabular-nums"
                  title="Local heartbeat send timing since unlock. Check GCS reception in PX4."
                >
                  GCS TX · {control.gcs_tx.age_ms ?? "—"} ms ago · max gap{" "}
                  {control.gcs_tx.max_gap_ms ?? "—"} ms
                </span>
              )}
              <Button
                size="sm"
                className="ml-auto"
                variant="outline"
                onClick={() => void lock()}
              >
                Lock
              </Button>
            </>
          ) : (
            <Link className="underline text-primary" to="/settings">
              Read-only · Unlock SITL control in Settings
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

export function FlightPanel({ planner }: { planner: boolean }) {
  const { control, vehicle, operator } = usePx4();
  const draft = useMissionStore((s) => s.points);
  const [alt, setAlt] = useState("");
  if (!operator || !vehicle || !control) return null;
  const busy = !!control.active;
  const ground = vehicle.telemetry.phase === "GROUND";
  const value = alt === "" ? control.params.MIS_TAKEOFF_ALT : Number(alt);
  const points = ["origin", "waypoint", "destination"].flatMap((kind) =>
    draft
      .filter((p) => p.kind === kind)
      .map(({ lat, lng, alt }) => ({ kind, lat, lng, alt })),
  );
  const ready =
    points[0]?.kind === "origin" && points.at(-1)?.kind === "destination";
  const holdReady = canUploadMission(vehicle);
  const uploaded =
    ready &&
    control.uploaded?.length === points.length &&
    points.every((p, i) => {
      const q = control.uploaded?.[i];
      return (
        q &&
        p.kind === q.kind &&
        p.lat === q.lat &&
        p.lng === q.lng &&
        p.alt === q.alt
      );
    });
  return (
    <section className="rounded-xl border bg-card p-3 space-y-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <strong>Flight controls</strong>
        <Button
          size="sm"
          disabled={busy || vehicle.armed || !ground}
          onClick={() => void fly("arm")}
        >
          Arm
        </Button>
        <label className="flex items-center gap-2">
          Above home (m)
          <Input
            className="w-20 h-8"
            type="number"
            min={2}
            max={30}
            step={0.5}
            placeholder={String(control.params.MIS_TAKEOFF_ALT ?? "2–30")}
            value={alt}
            onChange={(e) => setAlt(e.target.value)}
          />
        </label>
        <Button
          size="sm"
          disabled={
            busy || !vehicle.armed || !ground || !(value >= 2 && value <= 30)
          }
          onClick={() => void fly("takeoff", { altitude_m: value })}
        >
          Takeoff
        </Button>
        {["Hold", "Land", "RTL", "Disarm"].map((name) => (
          <Button
            key={name}
            size="sm"
            variant="outline"
            disabled={busy || !vehicle.armed || (name === "Disarm" && !ground)}
            onClick={() => void fly(name.toLowerCase())}
          >
            {name}
          </Button>
        ))}
      </div>
      {planner && (
        <div className="flex flex-wrap gap-2 items-center">
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !ready || !holdReady}
            onClick={() => void fly("upload", { points })}
          >
            Upload Mission to PX4
          </Button>
          <Button
            size="sm"
            disabled={busy || !uploaded || !holdReady}
            onClick={() => void fly("start", { points })}
          >
            Start Mission
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || ground}
            onClick={() => void fly("pause")}
          >
            Pause
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || ground}
            onClick={() => void fly("abort")}
          >
            Abort to Hold
          </Button>
          <span className="text-muted-foreground">
            {!holdReady
              ? `Wait for airborne Hold and a fresh position · now ${vehicle.flight_mode ?? "unknown"} / ${vehicle.telemetry.phase}`
              : uploaded
                ? "Upload acknowledged"
                : "Upload from airborne Hold · 500 m limit"}{" "}
            · Abort keeps the PX4 plan
          </span>
        </div>
      )}
    </section>
  );
}

export function Calibration() {
  const { recording: r, vehicle: v } = usePx4();
  const [phase, choose] = useState("FLIGHT");
  const [busy, set] = useState(false);
  if (!local || !v) return null;
  async function run(action: string) {
    set(true);
    try {
      toast.success(
        (await calibrate(action === "record" ? { action, phase } : { action }))
          .message,
      );
    } catch (e) {
      failure(e);
    } finally {
      set(false);
    }
  }
  return (
    <div className="space-y-2 py-2 text-xs">
      <strong>Calibrate from live flight</strong>
      <p className="text-muted-foreground">
        Record steady nominal flight for 15–30 seconds. Saving updates eligible
        fits. Sag and RPM need varying load.
      </p>
      {r ? (
        <>
          <p>
            {r.phase} · Vibration {r.v} · Power {r.p} · RPM {r.m ?? 0}
          </p>
          <Button size="sm" disabled={busy} onClick={() => void run("save")}>
            Save baseline
          </Button>
          <Button
            size="sm"
            disabled={busy}
            variant="ghost"
            onClick={() => void run("cancel")}
          >
            Discard
          </Button>
        </>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Calibration phase"
            className="rounded border bg-card p-2"
            value={phase}
            onChange={(e) => choose(e.target.value)}
          >
            <option>FLIGHT</option>
            <option>HOVER</option>
          </select>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !v.armed}
            onClick={() => void run("record")}
          >
            Record nominal baseline
          </Button>
        </div>
      )}
    </div>
  );
}

export function LiveLogs() {
  const events = usePx4((s) => s.control?.events);
  return (
    <section className="space-y-2">
      <h1 className="text-lg font-semibold">System Logs</h1>
      {!events?.length && <p>Waiting for PX4 status messages.</p>}
      {events
        ?.slice()
        .reverse()
        .map((e) => (
          <div className="flex gap-3 border-b py-2 text-xs" key={e.id}>
            <time className="text-muted-foreground">
              {new Date(e.at).toLocaleTimeString()}
            </time>
            <strong>{e.source}</strong>
            <span className={e.severity <= 4 ? "text-warning" : ""}>
              {e.text}
            </span>
          </div>
        ))}
    </section>
  );
}

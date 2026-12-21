import { usePx4 } from "@/services/px4";
import {
  Trash2,
  Download,
  XCircle,
  MapPin,
  Flag,
  CircleDot,
} from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { MissionMap } from "@/components/map/mission-map";
import { MissionStatusBar } from "@/components/mission/mission-status-bar";
import { useMissionStore } from "@/store/missionStore";
import { cn } from "@/lib/utils";
import type { PlanningMode } from "@/types/mission";

const MODE_BUTTONS: {
  mode: PlanningMode;
  label: string;
  icon: typeof MapPin;
}[] = [
  { mode: "origin", label: "Set Origin", icon: CircleDot },
  { mode: "waypoint", label: "Add Waypoint", icon: MapPin },
  { mode: "destination", label: "Set Destination", icon: Flag },
];

export default function MissionPlannerPage() {
  const demo = usePx4((s) => s.state === "demo");
  const storageError = useMissionStore((s) => s.storageError);
  const points = useMissionStore((s) => s.points);

  const planningMode = useMissionStore((s) => s.planningMode);
  const setPlanningMode = useMissionStore((s) => s.setPlanningMode);
  const removePoint = useMissionStore((s) => s.removePoint);
  const clearMission = useMissionStore((s) => s.clearMission);

  const origin = points.find((p) => p.kind === "origin");
  const destination = points.find((p) => p.kind === "destination");
  const canExport = Boolean(origin && destination);

  const exportDraft = () => {
    if (!origin || !destination) return;
    const route = [
      origin,
      ...points.filter((p) => p.kind === "waypoint"),
      destination,
    ];
    const url = URL.createObjectURL(
      new Blob(
        [JSON.stringify({ demo, draft: true, points: route }, null, 2)],
        { type: "application/json" },
      ),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "mare-mission-draft.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">
            Mission Planner
          </h1>
          <p className="text-xs text-muted-foreground">
            {demo
              ? "Design a mission and export a local draft offline"
              : "Draft saved in this browser. Origin is the first airborne waypoint. PX4 sets speed."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {MODE_BUTTONS.map(({ mode, label, icon: Icon }) => (
            <Button
              key={mode}
              size="sm"
              variant={planningMode === mode ? "default" : "outline"}
              className="gap-1.5"
              onClick={() =>
                setPlanningMode(planningMode === mode ? "none" : mode)
              }
            >
              <Icon className="size-3.5" />
              {label}
            </Button>
          ))}
        </div>
      </div>

      <MissionStatusBar />
      {storageError && (
        <p role="alert">
          Browser storage unavailable. Export this draft before leaving.
        </p>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <MissionMap />
        </div>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Mission Plan</CardTitle>
              <CardDescription>
                {points.length === 0
                  ? "Click a mode above, then click the map to place points"
                  : `${points.length} point${points.length === 1 ? "" : "s"} planned`}
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {points.length === 0 && (
              <div className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
                No mission points yet. A mission needs at least an origin and a
                destination before it can be exported.
              </div>
            )}

            {origin && (
              <PlanPointRow
                label="Origin"
                point={origin}
                badgeVariant="success"
                onRemove={() => removePoint(origin.id)}
              />
            )}
            {points
              .filter((p) => p.kind === "waypoint")
              .map((wp, i) => (
                <PlanPointRow
                  key={wp.id}
                  label={`Waypoint ${i + 1}`}
                  point={wp}
                  badgeVariant="primary"
                  onRemove={() => removePoint(wp.id)}
                />
              ))}
            {destination && (
              <PlanPointRow
                label="Destination"
                point={destination}
                badgeVariant="destructive"
                onRemove={() => removePoint(destination.id)}
              />
            )}

            {points.length > 0 && (
              <div className="flex gap-2 pt-2">
                <Button
                  variant="outline"
                  size="sm"
                  className="flex-1 gap-1.5"
                  onClick={clearMission}
                >
                  <XCircle className="size-3.5" />
                  Clear
                </Button>
                <Button
                  size="sm"
                  className="flex-1 gap-1.5"
                  disabled={!canExport}
                  onClick={exportDraft}
                >
                  <Download className="size-3.5" />
                  Export draft
                </Button>
              </div>
            )}
            {!origin || !destination
              ? points.length > 0 && (
                  <p className="pt-1 text-center text-[11px] text-muted-foreground">
                    A mission needs both an origin and a destination to export.
                  </p>
                )
              : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function PlanPointRow({
  label,
  point,
  badgeVariant,
  onRemove,
}: {
  label: string;
  point: { lat: number; lng: number; alt: number; speed: number };
  badgeVariant: "success" | "primary" | "destructive";
  onRemove: () => void;
}) {
  return (
    <div
      className={cn(
        "flex items-center gap-2.5 rounded-lg border p-2.5 transition-colors border-border",
      )}
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <p className="truncate text-xs font-medium">{label}</p>
          <Badge variant={badgeVariant} className="shrink-0">
            {point.alt} m above home
          </Badge>
        </div>
        <p className="mt-0.5 text-[10.5px] text-muted-foreground">
          {point.lat.toFixed(5)}, {point.lng.toFixed(5)}
        </p>
      </div>
      <Button
        variant="ghost"
        size="icon"
        className="size-7 shrink-0 text-muted-foreground hover:text-destructive"
        aria-label={`Remove ${label}`}
        onClick={onRemove}
      >
        <Trash2 className="size-3.5" />
      </Button>
    </div>
  );
}

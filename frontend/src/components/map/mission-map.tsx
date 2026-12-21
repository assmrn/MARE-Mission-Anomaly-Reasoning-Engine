import { usePx4 } from "@/services/px4";
import { useMemo, useEffect, useRef } from "react";
import {
  useMap,
  MapContainer,
  TileLayer,
  LayersControl,
  Marker,
  Polyline,
  Tooltip,
  ZoomControl,
} from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { toast } from "sonner";
import { MapPin } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useMissionStore } from "@/store/missionStore";
import {
  streetMapProvider,
  satelliteMapProvider,
  terrainMapProvider,
} from "@/lib/map-providers";
import { MissionPlanningClickHandler } from "./mission-planning-click-handler";
import { RecenterOnVehicleButton } from "./recenter-on-vehicle-button";
// One-time-per-mount warning if a base layer's tiles start failing (e.g. an
// ad-blocker or network policy blocks the provider's domain) — surfaced as a
// toast since LayersControl.BaseLayer requires a single plain TileLayer
// child, which rules out the richer inline fallback-banner treatment.
function tileErrorToast(providerName: string) {
  let warned = false;
  return () => {
    if (warned) return;
    warned = true;
    toast.warning(`${providerName} tiles unavailable`, {
      description:
        "This is often an ad-blocker, privacy extension, or network policy blocking the tile provider.",
    });
  };
}

function droneIcon(headingDeg: number, stale = false) {
  const color = stale ? "#94A3B8" : "#2563EB";
  return L.divIcon({
    className: "",
    html: `<div style="transform: rotate(${headingDeg}deg); width:26px; height:26px; display:flex; align-items:center; justify-content:center; opacity:${stale ? 0.6 : 1};">
      <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
        <circle cx="12" cy="12" r="11" fill="${color}" fill-opacity="0.18"/>
        <path d="M12 3L17 16H7L12 3Z" fill="${color}" stroke="white" stroke-width="1.2"/>
      </svg>
    </div>`,
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  });
}

function waypointIcon(status: "completed" | "active" | "pending") {
  const color =
    status === "completed"
      ? "#10B981"
      : status === "active"
        ? "#2563EB"
        : "#94A3B8";
  return L.divIcon({
    className: "",
    html: `<div style="width:14px;height:14px;border-radius:9999px;background:${color};border:2px solid white;box-shadow:0 1px 3px rgba(0,0,0,0.3);"></div>`,
    iconSize: [14, 14],
    iconAnchor: [7, 7],
  });
}

function draftPointIcon(
  kind: "origin" | "waypoint" | "destination",
  index?: number,
) {
  const color =
    kind === "origin"
      ? "#10B981"
      : kind === "destination"
        ? "#EF4444"
        : "#2563EB";
  const label =
    kind === "origin"
      ? "O"
      : kind === "destination"
        ? "D"
        : String(index ?? "");
  return L.divIcon({
    className: "",
    html: `<div style="width:22px;height:22px;border-radius:9999px;background:${color};border:2px solid white;box-shadow:0 1px 3px rgba(0,0,0,0.35);display:flex;align-items:center;justify-content:center;font:600 11px sans-serif;color:white;">${label}</div>`,
    iconSize: [22, 22],
    iconAnchor: [11, 11],
  });
}

function FirstPosition({ point }: { point: [number, number] | null }) {
  const map = useMap();
  const centered = useRef(false);
  useEffect(() => {
    if (!point) {
      centered.current = false;
      return;
    }
    if (!centered.current) {
      map.setView(point, Math.max(15, map.getZoom()), { animate: false });
      centered.current = true;
    }
  }, [map, point]);
  return null;
}

export function MissionMap() {
  const pos = usePx4((s) => s.vehicle?.position);
  const heading = pos?.heading_deg;

  const draftPoints = useMissionStore((s) => s.points);
  const planningMode = useMissionStore((s) => s.planningMode);

  const draftOrigin = draftPoints.find((p) => p.kind === "origin");
  const draftDestination = draftPoints.find((p) => p.kind === "destination");
  const draftWaypoints = draftPoints.filter((p) => p.kind === "waypoint");
  const hasDraftMission = draftPoints.length > 0;

  const draftPathLine = useMemo<[number, number][]>(() => {
    const ordered = [draftOrigin, ...draftWaypoints, draftDestination].filter(
      (p): p is NonNullable<typeof p> => Boolean(p),
    );
    return ordered.map((p) => [p.lat, p.lng]);
  }, [draftOrigin, draftWaypoints, draftDestination]);

  const uavPos: [number, number] | null = pos ? [pos.lat, pos.lon] : null;
  return (
    <Card className="relative isolate overflow-hidden">
      <CardHeader className="pointer-events-none max-sm:flex-wrap absolute left-0 right-0 top-0 z-[500] pr-16 flex-row items-start justify-between border-b-0 bg-gradient-to-b from-card/95 to-transparent pb-8">
        <div>
          <CardTitle>Mission Map</CardTitle>
          <p className="mt-0.5 hidden sm:flex items-center gap-1.5 text-[11px] text-muted-foreground">
            {pos ? "PX4 · filtered position" : "Waiting for position"}
            {planningMode !== "none" && (
              <Badge variant="primary" className="gap-1">
                <MapPin className="size-3" />
                Click map to set {planningMode}
              </Badge>
            )}
          </p>
        </div>
      </CardHeader>

      <div className="relative h-[420px] w-full lg:h-[clamp(390px,calc(100dvh-245px),680px)]">
        <MapContainer
          center={draftPathLine[0] ?? [47.397742, 8.545594]}
          zoom={12}
          scrollWheelZoom
          zoomControl={false}
          className="h-full w-full"
        >
          <LayersControl position="topright">
            <LayersControl.BaseLayer checked name={streetMapProvider.name}>
              <TileLayer
                url={streetMapProvider.url}
                attribution={streetMapProvider.attribution}
                eventHandlers={{
                  tileerror: tileErrorToast(streetMapProvider.name),
                }}
              />
            </LayersControl.BaseLayer>
            <LayersControl.BaseLayer name={satelliteMapProvider.name}>
              <TileLayer
                url={satelliteMapProvider.url}
                attribution={satelliteMapProvider.attribution}
                eventHandlers={{
                  tileerror: tileErrorToast(satelliteMapProvider.name),
                }}
              />
            </LayersControl.BaseLayer>
            <LayersControl.BaseLayer name={terrainMapProvider.name}>
              <TileLayer
                url={terrainMapProvider.url}
                attribution={terrainMapProvider.attribution}
                eventHandlers={{
                  tileerror: tileErrorToast(terrainMapProvider.name),
                }}
              />
            </LayersControl.BaseLayer>
          </LayersControl>
          <ZoomControl position="bottomright" />
          {<FirstPosition point={uavPos} />}
          <RecenterOnVehicleButton position={uavPos} />
          <MissionPlanningClickHandler />
          {hasDraftMission && (
            <>
              <Polyline
                positions={draftPathLine}
                pathOptions={{
                  color: "#2563EB",
                  weight: 2.5,
                  opacity: 0.85,
                  dashArray: "6 4",
                }}
              />
              {draftOrigin && (
                <Marker
                  position={[draftOrigin.lat, draftOrigin.lng]}
                  icon={draftPointIcon("origin")}
                >
                  <Tooltip direction="top" offset={[0, -10]}>
                    <div className="text-xs">
                      <p className="font-medium">Mission Origin</p>
                      <p className="text-muted-foreground">
                        {draftOrigin.lat.toFixed(5)},{" "}
                        {draftOrigin.lng.toFixed(5)}
                      </p>
                    </div>
                  </Tooltip>
                </Marker>
              )}
              {draftWaypoints.map((wp, i) => (
                <Marker
                  key={wp.id}
                  position={[wp.lat, wp.lng]}
                  icon={draftPointIcon("waypoint", i + 1)}
                >
                  <Tooltip direction="top" offset={[0, -10]}>
                    <div className="text-xs">
                      <p className="font-medium">Waypoint {i + 1}</p>
                      <p className="text-muted-foreground">
                        Alt {wp.alt} m above home
                      </p>
                    </div>
                  </Tooltip>
                </Marker>
              ))}
              {draftDestination && (
                <Marker
                  position={[draftDestination.lat, draftDestination.lng]}
                  icon={draftPointIcon("destination")}
                >
                  <Tooltip direction="top" offset={[0, -10]}>
                    <div className="text-xs">
                      <p className="font-medium">Mission Destination</p>
                      <p className="text-muted-foreground">
                        {draftDestination.lat.toFixed(5)},{" "}
                        {draftDestination.lng.toFixed(5)}
                      </p>
                    </div>
                  </Tooltip>
                </Marker>
              )}
            </>
          )}
          {uavPos && (
            <Marker
              position={uavPos}
              icon={
                heading == null ? waypointIcon("active") : droneIcon(heading)
              }
            >
              <Tooltip direction="top" offset={[0, -14]}>
                <div className="text-xs">
                  <p className="font-medium">{"PX4 · SITL"}</p>
                  <p>
                    {uavPos[0].toFixed(6)}, {uavPos[1].toFixed(6)}
                  </p>
                  <p>
                    {pos?.relative_m.toFixed(1) + " m above home"} ·{" "}
                    {pos?.speed_ms.toFixed(1)} m/s ·{" "}
                    {heading == null
                      ? "Heading unknown"
                      : heading.toFixed(0) + "°"}
                  </p>
                </div>
              </Tooltip>
            </Marker>
          )}
        </MapContainer>
      </div>
      <CardContent className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-border bg-surface py-2.5 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-primary" /> Drone
        </span>
        {
          <span>
            {pos
              ? pos.lat.toFixed(6) +
                ", " +
                pos.lon.toFixed(6) +
                " · " +
                pos.relative_m.toFixed(1) +
                " m above home"
              : "Position unavailable"}
          </span>
        }
        <Badge variant="outline" className="ml-auto">
          {hasDraftMission
            ? `${draftPoints.length} mission point${draftPoints.length === 1 ? "" : "s"} planned`
            : "Local draft"}
        </Badge>
      </CardContent>
    </Card>
  );
}

export type MissionSyncStatus = "PLANNED";
export type DraftPointKind = "origin" | "waypoint" | "destination";

export interface DraftMissionPoint {
  id: string;
  kind: DraftPointKind;
  lat: number;
  lng: number;
  alt: number;
  speed: number;
}

export type PlanningMode = "none" | "origin" | "waypoint" | "destination";

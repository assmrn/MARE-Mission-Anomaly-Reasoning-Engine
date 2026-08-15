import { create } from "zustand";

import type {
  DraftMissionPoint,
  DraftPointKind,
  MissionSyncStatus,
  PlanningMode,
} from "@/types/mission";

interface MissionState {
  points: DraftMissionPoint[];
  status: MissionSyncStatus;
  planningMode: PlanningMode;
  uploadError: string | null;
  lastSyncedFlightMode: string | null;

  setPlanningMode: (mode: PlanningMode) => void;
  placePoint: (kind: DraftPointKind, lat: number, lng: number) => void;
  removePoint: (id: string) => void;
  clearMission: () => void;

  storageError: boolean;
}

const key = "mare.sitl.draft.v1";
function readPoints(): DraftMissionPoint[] {
  try {
    const points = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (
      Array.isArray(points) &&
      points.every(
        (p) =>
          p &&
          ["origin", "waypoint", "destination"].includes(p.kind) &&
          typeof p.id === "string" &&
          [p.lat, p.lng, p.alt].every(Number.isFinite),
      )
    )
      return points;
  } catch {
    /* no local storage */
  }
  return [];
}

function makeId() {
  return `pt-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

const DEFAULT_ALT_M = 5;
const DEFAULT_SPEED_MS = 10;

export const useMissionStore = create<MissionState>((set) => ({
  storageError: false,
  points: readPoints(),
  status: "PLANNED",
  planningMode: "none",
  uploadError: null,
  lastSyncedFlightMode: null,

  setPlanningMode: (mode) => set({ planningMode: mode }),

  placePoint: (kind, lat, lng) => {
    const point: DraftMissionPoint = {
      id: makeId(),
      kind,
      lat,
      lng,
      alt: DEFAULT_ALT_M,
      speed: DEFAULT_SPEED_MS,
    };
    set((state) => {
      // Origin and destination are singletons — placing a new one replaces the old one.
      // Waypoints accumulate in the order placed.
      const withoutSameKindSingleton =
        kind === "waypoint"
          ? state.points
          : state.points.filter((p) => p.kind !== kind);
      return {
        points: [...withoutSameKindSingleton, point],
        planningMode: "none",
        status: state.status === "PLANNED" ? "PLANNED" : state.status, // placing points doesn't un-upload a mission; use Clear for that
      };
    });
  },

  removePoint: (id) =>
    set((state) => ({ points: state.points.filter((p) => p.id !== id) })),

  clearMission: () =>
    set({
      points: [],
      status: "PLANNED",
      planningMode: "none",
      uploadError: null,
      lastSyncedFlightMode: null,
    }),
}));

useMissionStore.subscribe((s, prev) => {
  if (s.points === prev.points) return;
  try {
    localStorage.setItem(key, JSON.stringify(s.points));
    if (s.storageError) useMissionStore.setState({ storageError: false });
  } catch {
    useMissionStore.setState({ storageError: true });
  }
});

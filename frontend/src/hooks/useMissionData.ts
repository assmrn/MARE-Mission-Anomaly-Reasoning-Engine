import {useQuery} from "@tanstack/react-query";
import * as api from "@/services/api";
import {usePx4} from "@/services/px4";

// Demo data is never returned while a real link is selected, even on link loss.
export function useDemoVehicle(){
  const demo=usePx4(s=>s.state==="demo");
  const {data}=useQuery({queryKey:["demo-vehicle"],queryFn:api.demoTelemetry,enabled:demo,refetchInterval:2000});
  return demo?data??null:null;
}

export function useMissionStatus() {
  return useQuery({ queryKey: ["mission-status"], queryFn: api.fetchMissionStatus, refetchInterval: 5000 });
}

export function useTelemetrySnapshot() {
  return useQuery({ queryKey: ["telemetry-snapshot"], queryFn: api.fetchTelemetrySnapshot, refetchInterval: 2000 });
}

export function useTelemetryHistory() {
  return useQuery({ queryKey: ["telemetry-history"], queryFn: api.fetchTelemetryHistory, refetchInterval: 10000 });
}

export function useWaypoints() {
  return useQuery({ queryKey: ["waypoints"], queryFn: api.fetchWaypoints, refetchInterval: 8000 });
}

export function useGeofences() {
  return useQuery({ queryKey: ["geofences"], queryFn: api.fetchGeofences, staleTime: Infinity });
}

export function useAnomalies() {
  return useQuery({ queryKey: ["anomalies"], queryFn: api.fetchAnomalies, refetchInterval: 8000 });
}

export function useAlerts() {
  return useQuery({ queryKey: ["alerts"], queryFn: api.fetchAlerts, refetchInterval: 8000 });
}

export function useWeather() {
  return useQuery({ queryKey: ["weather"], queryFn: api.fetchWeather, refetchInterval: 30000 });
}

export function useCameraFeeds() {
  return useQuery({ queryKey: ["camera-feeds"], queryFn: api.fetchCameraFeeds, refetchInterval: 5000 });
}

export function useLogs() {
  return useQuery({ queryKey: ["logs"], queryFn: api.fetchLogs, refetchInterval: 10000 });
}

export function useArchivedMissions() {
  return useQuery({ queryKey: ["archived-missions"], queryFn: api.fetchArchivedMissions, staleTime: Infinity });
}

export function useAirQualityZones(enabled: boolean) {
  return useQuery({ queryKey: ["air-quality"], queryFn: api.fetchAirQualityZones, enabled, staleTime: 5 * 60 * 1000 });
}

export function useWildfireZones(enabled: boolean) {
  return useQuery({ queryKey: ["wildfire-zones"], queryFn: api.fetchWildfireZones, enabled, staleTime: 5 * 60 * 1000 });
}

export function useOperatorProfile() {
  return useQuery({ queryKey: ["operator-profile"], queryFn: api.fetchOperatorProfile, staleTime: 60 * 1000 });
}

export function useCertifications() {
  return useQuery({ queryKey: ["certifications"], queryFn: api.fetchCertifications, staleTime: 5 * 60 * 1000 });
}

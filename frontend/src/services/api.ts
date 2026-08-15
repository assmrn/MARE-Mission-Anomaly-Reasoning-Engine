
import type {
  AirQualityZone,
  AlertItem,
  AnomalyEvent,
  ArchivedMission,
  CameraFeed,
  Certification,
  ChatMessage,
  CommandResponse,
  FlightCommandName,
  GeofenceZone,
  GotoRequest,
  LiveTelemetry,
  LogEntry,
  MissionStatus,
  MissionWaypointPayload,
  OperatorProfile,
  ReasoningReport,
  TelemetryHistoryPoint,
  TelemetrySnapshot,
  Waypoint,
  WeatherSnapshot,
  WildfireZone,
} from "@/types/mission";
import * as mock from "./mockData";

// ---------------------------------------------------------------------------
export async function demoTelemetry(): Promise<LiveTelemetry> {
  const t = mock.getTelemetrySnapshot();
  return {
    battery:{voltage:t.battery.voltage,current:t.battery.current,percentage:t.battery.percent,temperature:t.battery.temperatureC},
    motors:[],gps:{latitude:t.gps.lat,longitude:t.gps.lng,altitude:t.altitudeM,satellites:t.gps.satellites,hdop:t.gps.hdop},
    communication:{signal_strength:t.comms.signalPct,packet_loss:t.comms.packetLossPct,latency:t.comms.latencyMs},
    mission:{phase:"PLANNED",waypoint:0,altitude:t.altitudeM},
    velocity_ms:t.groundSpeedMs, heading_deg:t.gps.headingDeg,flight_mode:"HOLD",armed:false,
    home_lat:t.gps.lat,home_lng:t.gps.lng
  };
}
export async function getReasoning():Promise<ReasoningReport>{
  throw new Error("Live reasoning is unavailable in this public simulation.");
}
async function postCommand(_command:FlightCommandName):Promise<CommandResponse>{
  throw new Error("Flight commands are disabled in this public simulation.");
}
export const connectDrone = () => postCommand("connect");
export const armDrone = () => postCommand("arm");
export const disarmDrone = () => postCommand("disarm");
export const landDrone = () => postCommand("land");
export const holdDrone = () => postCommand("hold");
export const returnToLaunch = () => postCommand("rtl");
export const emergencyStopDrone = () => postCommand("emergency_stop");
export const takeoffDrone = (_altitudeM:number) => postCommand("takeoff");
export const gotoLocation = (_req:GotoRequest) => postCommand("connect");
export const uploadMission = (_points:MissionWaypointPayload[]) => postCommand("connect");
export const startMission = () => postCommand("connect");

// MOCK DATA — dashboard sections with no corresponding FastAPI endpoint yet
// (weather, cameras, alerts log, logs, archive, operator profile, copilot
// chat, mission waypoints/geofences). Swap these for real calls the same way
// as above once those endpoints exist; components only depend on the return
// types, not on where the data comes from.
// ---------------------------------------------------------------------------

const LATENCY_MS = 120;
function resolveAfter<T>(value: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(value), LATENCY_MS));
}

export async function fetchMissionStatus(): Promise<MissionStatus> {
  return resolveAfter(mock.getMissionStatus());
}

export async function fetchTelemetrySnapshot(): Promise<TelemetrySnapshot> {
  return resolveAfter(mock.getTelemetrySnapshot());
}

export async function fetchTelemetryHistory(): Promise<TelemetryHistoryPoint[]> {
  return resolveAfter(mock.getTelemetryHistory());
}

export async function fetchWaypoints(): Promise<Waypoint[]> {
  return resolveAfter(mock.WAYPOINTS);
}

export async function fetchGeofences(): Promise<GeofenceZone[]> {
  return resolveAfter(mock.GEOFENCES);
}

export async function fetchAnomalies(): Promise<AnomalyEvent[]> {
  return resolveAfter(mock.getAnomalies());
}

export async function fetchAlerts(): Promise<AlertItem[]> {
  return resolveAfter(mock.getAlerts());
}

export async function fetchWeather(): Promise<WeatherSnapshot> {
  return resolveAfter(mock.getWeather());
}

export async function fetchCameraFeeds(): Promise<CameraFeed[]> {
  return resolveAfter(mock.getCameraFeeds());
}

export async function fetchLogs(): Promise<LogEntry[]> {
  return resolveAfter(mock.getLogs());
}

export async function fetchArchivedMissions(): Promise<ArchivedMission[]> {
  return resolveAfter(mock.getArchivedMissions());
}

export async function fetchAirQualityZones(): Promise<AirQualityZone[]> {
  return resolveAfter(mock.getAirQualityZones());
}

export async function fetchWildfireZones(): Promise<WildfireZone[]> {
  return resolveAfter(mock.getWildfireZones());
}

export async function fetchOperatorProfile(): Promise<OperatorProfile> {
  return resolveAfter(mock.getOperatorProfile());
}

export async function updateOperatorProfile(patch: Partial<OperatorProfile>): Promise<OperatorProfile> {
  return resolveAfter({ ...mock.getOperatorProfile(), ...patch });
}

export async function fetchCertifications(): Promise<Certification[]> {
  return resolveAfter(mock.getCertifications());
}

const COPILOT_RESPONSES: Record<string, string> = {
  battery:
    "Battery is at 71% with a stable discharge curve — voltage and cell temperature are within nominal range. Estimated time remaining at current draw is ~31 minutes, well inside the mission window.",
  anomaly:
    "The active anomaly (AN-1042) is a gradual vibration drift on Motor RR consistent with early bearing wear. Confidence is 91%. It's not mission-critical yet — I'd recommend continuing and flagging Motor RR for inspection at recovery.",
  weather:
    "Current conditions are within safe-to-fly limits: wind 18 km/h from the WSW, 8% rain probability, 12km visibility. The forecast shows conditions holding steady for the next 4 hours before wind picks up slightly.",
  route:
    "Given current wind compensation (4.1°) and remaining battery margin, the planned route to WP-05 is still optimal. An alternate corridor south of the ridge would save ~40s but passes closer to the restricted zone boundary.",
  default:
    "I've cross-checked telemetry, the AI reasoning log, and current weather — everything is nominal outside the Motor RR advisory. Ask me about battery, the active anomaly, weather, or route options for more detail.",
};

export async function sendCopilotMessage(message: string): Promise<ChatMessage> {
  const key = Object.keys(COPILOT_RESPONSES).find((k) => message.toLowerCase().includes(k));
  const content = COPILOT_RESPONSES[key ?? "default"];
  return resolveAfter({
    id: `msg-${Date.now()}`,
    role: "assistant",
    content,
    timestampISO: new Date().toISOString(),
  });
}

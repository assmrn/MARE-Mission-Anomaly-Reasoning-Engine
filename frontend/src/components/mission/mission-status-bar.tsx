import {Radio,FlaskConical,Bot,Satellite} from "lucide-react";
import {Badge} from "@/components/ui/badge";
import {usePx4,labels} from "@/services/px4";

export function MissionStatusBar(){
  const {state,vehicle:v,udp,operator}=usePx4();
  const demo=state==="demo";
  return <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface px-3 py-2">
    <Badge variant={demo?"outline":v?"success":"warning"} dot>
      <Radio className="size-3"/>{demo?"PX4 Simulation":labels[state]}
    </Badge>
    {demo?<Badge variant="outline"><FlaskConical className="size-3"/>Demo Telemetry</Badge>:
      <Badge variant={v?"success":"outline"}><Satellite className="size-3"/>{v?"Live SITL":"SITL"} · UDP {udp}</Badge>}
    <Badge variant="outline" dot>{demo?"Mission Planned":"Local draft"}</Badge>
    {v && <>
      <Badge variant={v.armed?"warning":"outline"}>{v.armed?"Armed":"Disarmed"}</Badge>
      {v.flight_mode && <Badge variant="outline">{v.flight_mode}</Badge>}
      {!v.position && <Badge variant="warning">Position unavailable</Badge>}
      {v.fix!=null && v.fix<2 && <Badge variant="warning">No GPS fix</Badge>}
    </>}
    {demo?<Badge className="gap-1 bg-purple-500 text-white hover:bg-purple-600"><Bot className="size-3"/>Simulated AI</Badge>:
      <Badge variant="primary">{operator?"SITL control":"Read-only"}</Badge>}
  </div>
}

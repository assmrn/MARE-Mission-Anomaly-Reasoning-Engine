import { useEffect, useState } from "react";
import { Pause, Play, RotateCcw } from "lucide-react";
import { LineChart, Line, CartesianGrid, ResponsiveContainer, ReferenceLine, XAxis, YAxis, Tooltip } from "recharts";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import flights from "@/services/replay";

const data = flights[0].map((x,i)=>({seconds:x.time_s, nominal:flights[1][i].rpm[2], faulted:x.rpm[2]}));
const last=data.length-1;

export function Replay(){
  const [index,setIndex]=useState(12);
  const [playing,setPlaying]=useState(false);
  const [scenario,setScenario]=useState(0);
  const sample=flights[scenario][index];
  function jump(i:number){setPlaying(false);setIndex(i)}
  useEffect(()=>{
    if (!playing) return;
    if(index===last){setPlaying(false);return}
    const id=window.setTimeout(()=>setIndex(index+1),200);
    return ()=> window.clearTimeout(id);
  },[index,playing]);
  return <Card>
    <CardHeader className="flex-wrap">
      <div><CardTitle>Motor 3 · RPM</CardTitle><CardDescription>4S quad · Synthetic replay · 5 Hz · Calibrated on nominal flight</CardDescription></div>
      <div className="flex gap-1">
        {["Faulted","Nominal"].map((s,i)=><Button key={s} size="sm" variant={scenario===i?"default":"outline"} onClick={()=>setScenario(i)}>{s}</Button>)}
      </div>
    </CardHeader>
    <CardContent className="space-y-4">
      <ResponsiveContainer width="100%" height={210}>
        <LineChart data={data}>
          <CartesianGrid stroke="hsl(var(--border))" vertical={false}/>
          <XAxis dataKey="seconds" unit="s" tick={{fontSize:11}} minTickGap={28}/>
          <YAxis width={48} tick={{fontSize:11}}/>
          <Tooltip contentStyle={{background:"hsl(var(--popover))",borderRadius:8,fontSize:12}} labelFormatter={v=>v+" s"}/>
          <Line dataKey="nominal" name="Nominal RPM" stroke="#10b981" dot={false} strokeWidth={2} isAnimationActive={false}/>
          {!scenario && <Line dataKey="faulted" name="Faulted RPM" stroke="#608fee" dot={false} strokeWidth={2} isAnimationActive={false}/>}
          <ReferenceLine x={sample.time_s} stroke="#F59E0B" strokeWidth={2}/>
        </LineChart>
      </ResponsiveContainer>
      <div className="flex items-center gap-3">
        <Button size="icon" aria-label="Restart replay" variant="outline" onClick={()=>jump(0)}><RotateCcw/></Button>
        <Button size="sm" onClick={()=>{if(index===last)setIndex(0);setPlaying(!playing)}}>{playing?<Pause/>:<Play/>}{playing?"Pause":"Play"}</Button>
        <input className="min-w-0 flex-1" aria-label="Replay time" type="range" min={0} max={last} value={index} onChange={e=>jump(+e.target.value)}/>
        <span className="mono text-xs">{sample.time_s.toFixed(1)} s</span>
      </div>
      {!scenario && <div className="flex gap-2 flex-wrap"><Button size="sm" variant="outline" onClick={()=>jump(12)}>2.4 s · Motor drop</Button><Button size="sm" variant="outline" onClick={()=>jump(36)}>7.2 s · Voltage drop</Button></div>}
      <div className="flex flex-wrap gap-3 text-sm tabular-nums"><span>{sample.phase}</span><span>{sample.rpm[2]} rpm</span><span>{sample.voltage_v.toFixed(2)} V</span><span>{sample.current_a} A</span><span>{sample.remaining_pct}%</span><span>{sample.vibration_m_s2} m/s²</span></div>
      <div className="flex flex-wrap gap-2">{Object.entries(sample.rules).map(([key,value])=>
        <Badge key={key} variant={value==="ALERT"?"warning":value==="UNKNOWN"?"outline":"success"} dot>{key} · {value.replace("_"," ")}</Badge>)}</div>
    </CardContent>
  </Card>
}

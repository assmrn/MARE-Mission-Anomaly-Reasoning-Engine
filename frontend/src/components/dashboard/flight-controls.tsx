import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { LinkButton } from "@/components/px4-connection";

export function FlightControls(){
  return <Card>
    <CardHeader><div>
      <CardTitle>PX4 SITL</CardTitle>
      <CardDescription>Switch from the demo to a local MAVLink stream.</CardDescription>
    </div></CardHeader>
    <CardContent className="flex flex-wrap gap-2 items-center">
      <LinkButton/>
      <p className="text-xs text-muted-foreground">Read-only · Flight commands disabled</p>
    </CardContent>
  </Card>;
}

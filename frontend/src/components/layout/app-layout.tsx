import { useEffect } from "react";
import { OverrideBar, FlightPanel, LiveLogs } from "@/components/sitl-controls";
import { LiveService } from "@/components/live-services";
import { Outlet, useLocation } from "react-router-dom";
import { Sidebar } from "./sidebar";
import { Topbar } from "./topbar";
import { Replay } from "@/components/telemetry-panel/replay";
import { LinkButton } from "@/components/px4-connection";
import { usePx4, lock } from "@/services/px4";
import { LinkNote, ConnectionDialog } from "@/components/px4-connection";
import { Px4Telemetry } from "@/components/px4-telemetry";

export function AppLayout() {
  useEffect(
    () => () => {
      void lock();
    },
    [],
  );
  const link = usePx4((s) => s.state !== "demo");
  const path = useLocation().pathname.replace(/\/+$/, "").toLowerCase();
  const content = ![
    "/dashboard",
    "/telemetry",
    "/logs",
    "/weather",
    "/archive",
    "/cameras",
    "/copilot",
  ].includes(path) ? (
    <Outlet />
  ) : !link ? (
    path === "/dashboard" || path === "/telemetry" ? (
      <Replay />
    ) : (
      <div className="space-y-4 rounded-xl border bg-card p-6">
        <h2 className="font-semibold">Local bridge required</h2>
        <p>
          Open the local console for live services. Offline replay is available
          on the Telemetry tab.
        </p>
        <LinkButton />
      </div>
    )
  ) : path === "/dashboard" || path === "/telemetry" ? (
    <Px4Telemetry dashboard={path === "/dashboard"} />
  ) : path === "/logs" ? (
    <LiveLogs />
  ) : (
    <LiveService key={path} path={path} />
  );
  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar />
        {link && <OverrideBar />}
        <main className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1600px] px-4 pt-2 pb-6 md:px-6 space-y-3">
            <LinkNote />
            {link && (path === "/dashboard" || path === "/planner") && (
              <FlightPanel planner={path === "/planner"} />
            )}
            {content}
          </div>
        </main>
      </div>

      <ConnectionDialog />
    </div>
  );
}

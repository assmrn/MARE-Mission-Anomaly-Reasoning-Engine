import { Menu, Satellite, BatteryMedium } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { ThemeSwitcher } from "./theme-switcher";
import { LiveClock } from "./live-clock";
import { MobileNav } from "./mobile-nav";
import { LinkButton } from "@/components/px4-connection";
import { usePx4 } from "@/services/px4";

export function Topbar() {
  const { vehicle, state, operator } = usePx4();
  const demo = state === "demo";
  const sats = vehicle?.satellites;
  const pct = vehicle?.telemetry.remaining_pct;
  const [mobileOpen, setMobileOpen] = useState(false);
  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border bg-surface px-4">
      <Button
        variant="ghost"
        size="icon"
        className="lg:hidden"
        onClick={() => setMobileOpen(true)}
        aria-label="Open navigation"
      >
        <Menu />
      </Button>
      <MobileNav open={mobileOpen} onOpenChange={setMobileOpen} />

      <div className="flex items-center gap-2 min-w-0">
        <span className="hidden sm:inline text-sm font-semibold tracking-tight truncate">
          {demo ? "MARE Mission Console" : "PX4 SITL"}
        </span>
        <Badge
          variant="outline"
          dot
          className="hidden sm:inline-flex capitalize"
        >
          {demo ? "Offline" : operator ? "SITL control" : "Read-only"}
        </Badge>
      </div>

      <Separator orientation="vertical" className="hidden md:block h-6" />

      <LinkButton />
      <div className="hidden lg:flex items-center gap-3 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <Satellite className="size-3.5 text-primary" />
          GPS {sats != null ? sats + " sats" : "—"}
        </span>
        <span className="flex items-center gap-1.5">
          <BatteryMedium className="size-3.5 text-success" />
          {pct != null ? pct.toFixed(0) + "%" : "—"}
        </span>
      </div>

      <div className="ml-auto flex items-center gap-1.5">
        <LiveClock />

        <ThemeSwitcher />
      </div>
    </header>
  );
}

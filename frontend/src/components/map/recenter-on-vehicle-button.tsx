import { useMap } from "react-leaflet";
import { LocateFixed } from "lucide-react";
import { Button } from "@/components/ui/button";

export function RecenterOnVehicleButton({
  position,
  disabled,
}: {
  position: [number, number] | null;
  disabled?: boolean;
}) {
  const map = useMap();

  return (
    <div className="absolute bottom-3 left-3 z-[500]">
      <Button
        variant="secondary"
        size="icon"
        className="bg-surface/90 shadow-elevated backdrop-blur"
        aria-label="Center map on vehicle"
        disabled={disabled || !position}
        onClick={() =>
          position &&
          map.flyTo(position, Math.max(map.getZoom(), 15), { duration: 0.8 })
        }
      >
        <LocateFixed className="size-3.5" />
      </Button>
    </div>
  );
}

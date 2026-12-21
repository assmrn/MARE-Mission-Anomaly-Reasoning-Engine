import { useState } from "react";
import { Clipboard, Download, Radio, Unplug } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  usePx4,
  labels,
  pair,
  local,
  localUrl,
  hostedUrl,
  showConnection,
  disconnect,
} from "@/services/px4";

export function LinkButton() {
  const state = usePx4((s) => s.state);
  return (
    <Button
      size="sm"
      variant="outline"
      className="gap-1.5 shrink-0"
      onClick={() => showConnection()}
    >
      <Radio
        className={
          state === "connected"
            ? "text-success"
            : state === "demo"
              ? "text-primary"
              : "text-warning"
        }
      />
      {labels[state]}
    </Button>
  );
}

export function LinkNote() {
  const { state, udp, reason } = usePx4();
  if (state === "demo" || state === "connected") return null;
  return (
    <div
      role="status"
      className="rounded-lg border border-border bg-surface px-3 py-2 text-xs text-warning"
    >
      {state === "pairing"
        ? "Connecting to the local MARE bridge…"
        : reason
          ? reason
          : (state === "lost"
              ? "PX4 heartbeat lost. Readings cleared. "
              : "Bridge online. ") +
            "Waiting for a PX4 heartbeat on UDP " +
            udp +
            ". Run SITL in the same WSL distribution."}
      <button className="ml-2 underline" onClick={() => showConnection()}>
        Connection details
      </button>
    </div>
  );
}

const bundle = hostedUrl + "/mare-px4.zip";
const command =
  "curl -fL " + bundle + " -o mare-px4.zip && python3 mare-px4.zip";
export function ConnectionDialog() {
  const { open, state, vehicle, udp, reason } = usePx4();
  const [code, setCode] = useState("");
  const [copied, setCopied] = useState("");
  const close = () => {
    setCode("");
    setCopied("");
    showConnection(false);
  };
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied("Copied");
    } catch {
      setCopied("Select the command to copy it manually.");
    }
  }
  return (
    <Dialog open={open} onOpenChange={(v) => (v ? showConnection() : close())}>
      <DialogContent className="w-[calc(100%-24px)] max-w-lg max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex gap-2 items-center">
            <Radio className="size-4 text-primary" />
            PX4 SITL connection
          </DialogTitle>
          <DialogDescription>
            PX4 MAVLink · UDP {udp} · advisory only
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3 text-xs leading-relaxed">
          {state !== "demo" && (
            <div
              className="rounded-lg border border-border bg-surface p-3"
              role="status"
            >
              <p className={vehicle ? "text-success" : "text-warning"}>
                {labels[state]}
              </p>
              {vehicle ? (
                <p>
                  System {vehicle.system_id} · Heartbeat{" "}
                  {vehicle.heartbeat_age_ms} ms ago ·{" "}
                  {vehicle.armed ? "Armed" : "Disarmed"}
                </p>
              ) : (
                <p>
                  {reason ||
                    (state === "pairing"
                      ? "Contacting the bridge…"
                      : "Check SITL and the UDP port. MARE will keep listening.")}
                </p>
              )}
            </div>
          )}
          {!local && !vehicle && (
            <>
              <p>
                <b>1. Start PX4 SITL.</b> From your PX4-Autopilot folder in WSL,
                run <code>make px4_sitl gz_x500</code> if it isn’t already
                running.
              </p>
              <div>
                <p>
                  <b>2. Start the bridge.</b> Use a second terminal in the same
                  WSL distribution with Python 3.11+. Leave it running.
                </p>
                <div className="mt-2 rounded-lg border border-border bg-muted p-3">
                  <code className="select-all break-all">{command}</code>
                  <div className="flex flex-wrap items-center justify-between mt-2 gap-1">
                    <Button size="sm" variant="outline" onClick={copy}>
                      <Clipboard />
                      {copied || "Copy command"}
                    </Button>
                    <a
                      className="flex items-center gap-1 text-primary"
                      href={bundle}
                      download="mare-px4.zip"
                    >
                      <Download className="size-3" />
                      Download ZIP
                    </a>
                  </div>
                </div>
              </div>
              <p>
                <b>3. View telemetry.</b>{" "}
                <a
                  className="underline text-primary"
                  href={localUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  Open the local console
                </a>{" "}
                for automatic pairing, or enter the terminal code below to use
                this tab.
              </p>
              <form
                className="flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  pair(code.trim());
                  setCode("");
                }}
              >
                <Input
                  type="password"
                  placeholder="Pairing code"
                  aria-label="Pairing code"
                  autoComplete="off"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
                <Button
                  type="submit"
                  disabled={
                    !/^[a-f0-9]{24}$/.test(code.trim()) || state === "pairing"
                  }
                >
                  Pair
                </Button>
              </form>
            </>
          )}
          {local && state === "demo" && (
            <Button onClick={() => location.reload()}>
              Reconnect to local bridge
            </Button>
          )}
          <p className="text-muted-foreground">
            The bridge listens on this computer only. Pairing lets this tab read
            its telemetry. Map providers receive requests for the area you view.
            Public pairing is read-only. Local SITL control requires
            --enable-control and a separate unlock in Settings.
          </p>
          {state !== "demo" && (
            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  disconnect();
                  close();
                }}
              >
                <Unplug />
                Disconnect to offline mode
              </Button>
              <Button size="sm" onClick={close}>
                Back to console
              </Button>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

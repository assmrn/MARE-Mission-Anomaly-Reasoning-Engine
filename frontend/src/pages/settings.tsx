import { Unlock } from "@/components/sitl-controls";
import { LinkButton } from "@/components/px4-connection";
import { ThemeSwitcher } from "@/components/layout/theme-switcher";
export default function Settings() {
  return (
    <section className="space-y-4 max-w-3xl">
      <h1 className="text-lg font-semibold">Settings</h1>
      <div className="bg-card rounded-xl border p-5 space-y-3">
        <h2>PX4 connection</h2>
        <LinkButton />
        <Unlock />
      </div>
      <div className="flex bg-card rounded-xl border p-5 items-center justify-between">
        Console appearance <ThemeSwitcher />
      </div>
    </section>
  );
}

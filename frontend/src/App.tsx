import { HashRouter, Routes, Route, Navigate } from "react-router-dom";
import { AppLayout } from "@/components/layout/app-layout";
import MissionPlanner from "@/pages/mission-planner";
import Settings from "@/pages/settings";
export default function App() {
  return (
    <HashRouter>
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/planner" element={<MissionPlanner />} />
          <Route path="/settings" element={<Settings />} />
          {[
            "dashboard",
            "telemetry",
            "logs",
            "weather",
            "archive",
            "cameras",
            "copilot",
          ].map((page) => (
            <Route key={page} path={"/" + page} element={null} />
          ))}
          <Route path="*" element={<Navigate to="/planner" replace />} />
        </Route>
      </Routes>
    </HashRouter>
  );
}

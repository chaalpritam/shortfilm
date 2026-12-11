import { useEffect, useState } from "react";

import ProjectPage from "./pages/ProjectPage";
import ProjectsPage from "./pages/ProjectsPage";
import SettingsPage from "./pages/SettingsPage";

// Tiny hash router: #/ · #/projects/<id> · #/settings
function useRoute(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export default function App() {
  const [section, id] = useRoute();
  let page = <ProjectsPage />;
  if (section === "projects" && id) page = <ProjectPage projectId={id} />;
  if (section === "settings") page = <SettingsPage />;

  return (
    <div className="app">
      <header className="topbar">
        <a href="#/" className="brand">Shortfilm</a>
        <nav>
          <a href="#/" className={!section ? "active" : ""}>Projects</a>
          <a href="#/settings" className={section === "settings" ? "active" : ""}>Settings</a>
        </nav>
      </header>
      <main>{page}</main>
    </div>
  );
}

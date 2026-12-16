import { useCallback, useEffect, useState } from "react";
import { getHealth } from "./api";
import { BrandLogoIcon, ShieldCheckIcon, UserIcon } from "./components/Icons";
import { LineReviewPage } from "./pages/LineReviewPage";
import { NewRequestPage } from "./pages/NewRequestPage";
import { QuoteExportPage } from "./pages/QuoteExportPage";
import { ReportsPage } from "./pages/ReportsPage";
import { DEMO_ACTORS, type DemoActor, type HealthResponse } from "./types";

type AppRoute =
  | { name: "intake" }
  | { name: "review"; rfqId: number }
  | { name: "quotes"; rfqId: number }
  | { name: "reports" };

const ACTOR_STORAGE_KEY = "devismatch_demo_actor_id";

function parseRoute(pathname: string): AppRoute {
  if (/^\/reports\/?$/.test(pathname)) {
    return { name: "reports" };
  }
  const quotesMatch = pathname.match(/^\/rfqs\/(\d+)\/quotes\/?$/);
  if (quotesMatch) {
    return { name: "quotes", rfqId: Number(quotesMatch[1]) };
  }
  const reviewMatch = pathname.match(/^\/rfqs\/(\d+)\/?$/);
  if (reviewMatch) {
    return { name: "review", rfqId: Number(reviewMatch[1]) };
  }
  return { name: "intake" };
}

function loadInitialActor(): DemoActor {
  try {
    const saved = window.sessionStorage.getItem(ACTOR_STORAGE_KEY);
    const found = DEMO_ACTORS.find((a) => a.id === saved);
    if (found) return found;
  } catch {
    // Ignore storage access restrictions.
  }
  return DEMO_ACTORS[0];
}

export function App() {
  const [route, setRoute] = useState<AppRoute>(() => parseRoute(window.location.pathname));
  const [lastRfqId, setLastRfqId] = useState<number | null>(() => {
    const initial = parseRoute(window.location.pathname);
    return initial.name === "review" || initial.name === "quotes" ? initial.rfqId : null;
  });
  const [actor, setActor] = useState<DemoActor>(loadInitialActor);
  const [health, setHealth] = useState<HealthResponse | null>(null);

  const navigate = useCallback((path: string) => {
    if (window.location.pathname !== path) {
      window.history.pushState({}, "", path);
    }
    const next = parseRoute(path);
    setRoute(next);
    if (next.name === "review" || next.name === "quotes") {
      setLastRfqId(next.rfqId);
    }
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const next = parseRoute(window.location.pathname);
      setRoute(next);
      if (next.name === "review" || next.name === "quotes") {
        setLastRfqId(next.rfqId);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    getHealth()
      .then(setHealth)
      .catch(() => setHealth(null));
  }, []);

  const handleActorChange = (actorId: string) => {
    const found = DEMO_ACTORS.find((a) => a.id === actorId);
    if (!found) return;
    setActor(found);
    try {
      window.sessionStorage.setItem(ACTOR_STORAGE_KEY, found.id);
    } catch {
      // Ignore storage access restrictions.
    }
  };

  const activeRfqId =
    route.name === "review" || route.name === "quotes" ? route.rfqId : lastRfqId;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand-group">
            <button type="button" className="brand-link" onClick={() => navigate("/")}>
              <BrandLogoIcon className="brand-logo" />
              <span className="brand-text">
                <span className="brand-name">DevisMatch</span>
                <span className="brand-sub">French RFQ-to-Quote Workbench</span>
              </span>
            </button>
            <div className="env-pills">
              <span className="env-pill">
                <span
                  className={`status-dot ${health?.database === "ok" ? "status-dot-ok" : "status-dot-warn"}`}
                />
                Synthetic Data
              </span>
              <span className="env-pill">ERP: {health?.erp_mode ?? "mock"}</span>
              <span className="env-pill">AI: {health?.ai_mode ?? "off"}</span>
            </div>
          </div>

          <nav className="nav-steps" aria-label="Workflow steps">
            <button
              type="button"
              aria-label="1. New Request"
              className={`nav-btn ${route.name === "intake" ? "active" : ""}`}
              onClick={() => navigate("/")}
            >
              <span className="step-index">1</span>
              <span>New Request</span>
            </button>
            <button
              type="button"
              aria-label="2. Line Review"
              className={`nav-btn ${route.name === "review" ? "active" : ""}`}
              disabled={activeRfqId === null}
              onClick={() => activeRfqId !== null && navigate(`/rfqs/${activeRfqId}`)}
            >
              <span className="step-index">2</span>
              <span>Line Review</span>
            </button>
            <button
              type="button"
              aria-label="3. Quote & Export"
              className={`nav-btn ${route.name === "quotes" ? "active" : ""}`}
              disabled={activeRfqId === null}
              onClick={() => activeRfqId !== null && navigate(`/rfqs/${activeRfqId}/quotes`)}
            >
              <span className="step-index">3</span>
              <span>Quote &amp; Export</span>
            </button>
            <button
              type="button"
              aria-label="4. AI Reports"
              className={`nav-btn ${route.name === "reports" ? "active" : ""}`}
              onClick={() => navigate("/reports")}
            >
              <span className="step-index">4</span>
              <span>AI Reports</span>
            </button>
          </nav>

          <div className="actor-box">
            <span className={`actor-role-pill ${actor.role}`}>
              {actor.role === "approver" ? (
                <ShieldCheckIcon className="icon" />
              ) : (
                <UserIcon className="icon" />
              )}
              {actor.role}
            </span>
            <select
              id="actor-switcher"
              aria-label="Demo role"
              className="actor-select"
              value={actor.id}
              onChange={(e) => handleActorChange(e.target.value)}
            >
              {DEMO_ACTORS.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </header>

      <main className="main-container">
        {route.name === "intake" && <NewRequestPage onOpenRfq={(id) => navigate(`/rfqs/${id}`)} />}
        {route.name === "review" && (
          <LineReviewPage
            rfqId={route.rfqId}
            actor={actor}
            onNavigateQuotes={() => navigate(`/rfqs/${route.rfqId}/quotes`)}
            onNavigateHome={() => navigate("/")}
          />
        )}
        {route.name === "quotes" && (
          <QuoteExportPage
            rfqId={route.rfqId}
            actor={actor}
            erpMode={health?.erp_mode ?? "mock"}
            onNavigateReview={() => navigate(`/rfqs/${route.rfqId}`)}
          />
        )}
        {route.name === "reports" && <ReportsPage />}
      </main>

      <footer className="footer-note">
        DevisMatch AI v2.0 · Self-hosted CPU models (zero external LLM APIs) · Synthetic data (EUR
        HT) ·{" "}
        {health?.erp_mode === "odoo"
          ? "Connected to Odoo 19 External JSON-2 API (draft quotations only)."
          : "Default ERP mode uses a local mock adapter (optional Odoo 19 sandbox supported)."}
      </footer>
    </div>
  );
}

import React, { useEffect } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, MemoryRouter, NavLink, Route, Routes, Link, useLocation } from "react-router-dom";
import { STATIC, api } from "./api";
import { useAsync } from "./components/ui";
import "./styles.css";
import Home from "./pages/Home";
import MatchPage from "./pages/Match";
import Standings from "./pages/Standings";
import Validation from "./pages/Validation";
import Status from "./pages/Status";

const Router = STATIC ? MemoryRouter : BrowserRouter;

function SnapshotBanner() {
  const st = useAsync(() => api.status(), []);
  const at = st.data?.snapshot?.generated_at;
  return (
    <div className="snapshot">
      <div className="container">
        Instantánea estática{at ? ` generada el ${new Date(at + "Z").toLocaleString("es-ES", { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" })}` : ""}.
        Los datos y pronósticos no se actualizan en vivo; para eso hay que ejecutar el servidor.
      </div>
    </div>
  );
}

function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);
  return null;
}

function App() {
  return (
    <Router>
      <ScrollToTop />
      {STATIC && <SnapshotBanner />}
      <header className="topbar">
        <div className="container">
          <Link to="/" className="brand">
            <span className="mark"><span>★</span></span>
            <b>UCL <em>PREDICTION</em> ENGINE</b>
          </Link>
          <nav className="nav">
            <NavLink to="/" end>Partidos</NavLink>
            <NavLink to="/clasificacion">Clasificación</NavLink>
            <NavLink to="/validacion">Validación del modelo</NavLink>
            <NavLink to="/estado">Fuentes y estado</NavLink>
          </nav>
        </div>
      </header>
      <main className="container">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/partido/:id" element={<MatchPage />} />
          <Route path="/clasificacion" element={<Standings />} />
          <Route path="/validacion" element={<Validation />} />
          <Route path="/estado" element={<Status />} />
        </Routes>
      </main>
      <footer className="container">
        Pronósticos estadísticos con incertidumbre explícita. No son garantía de resultado ni consejo de apuesta.
        Datos: ESPN (resultados y estadísticas), Transfermarkt (bajas), Open-Meteo (clima). Sin afiliación con la UEFA.
      </footer>
    </Router>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

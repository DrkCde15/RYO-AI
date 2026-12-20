import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

try {
  if (window.localStorage.getItem("ryo.desktop.theme") === "light") {
    document.documentElement.dataset.theme = "light";
  }
} catch {
  // localStorage indisponível: mantém o tema escuro padrão.
}

const container = document.getElementById("root");
if (!container) {
  throw new Error("Elemento #root não encontrado");
}

createRoot(container).render(<App />);

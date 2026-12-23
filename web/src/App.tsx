import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect } from "react";
import { createBrowserRouter, RouterProvider } from "react-router";
import { queryClient } from "./api/client";
import { useMe } from "./api/queries";
import { Layout } from "./components/Layout";
import { Bots } from "./pages/Bots";
import { Log } from "./pages/Log";
import { Login } from "./pages/Login";
import { Newera } from "./pages/Newera";
import { NeweraProject } from "./pages/NeweraProject";
import { Night } from "./pages/Night";
import { Orcestr } from "./pages/Orcestr";
import { OrcestrNewBot } from "./pages/OrcestrNewBot";
import { OrcestrServer } from "./pages/OrcestrServer";
import { OrcestrService } from "./pages/OrcestrService";
import { Study } from "./pages/Study";
import { Today } from "./pages/Today";
import { Week } from "./pages/Week";

const router = createBrowserRouter([
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: <Today /> },
      { path: "week", element: <Week /> },
      { path: "newera", element: <Newera /> },
      { path: "newera/:id", element: <NeweraProject /> },
      { path: "orcestr", element: <Orcestr /> },
      { path: "orcestr/:server", element: <OrcestrServer /> },
      { path: "orcestr/:server/new", element: <OrcestrNewBot /> },
      { path: "orcestr/:server/:service", element: <OrcestrService /> },
      { path: "bots", element: <Bots /> },
      { path: "study", element: <Study /> },
      { path: "night", element: <Night /> },
      { path: "log", element: <Log /> },
    ],
  },
]);

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Gate />
    </QueryClientProvider>
  );
}

function Gate() {
  const me = useMe();
  const next = me.data ? safeNext() : null;
  useEffect(() => {
    if (next) window.location.replace(next);
  }, [next]);
  if (me.isPending || next) return null;
  return me.data ? <RouterProvider router={router} /> : <Login />;
}

/**
 * Сюда отправляет Caddy с соседних сайтов (?next=https://example.com/...). После входа — обратно,
 * но только на свой домен и его поддомены: хаб на hub.example.com → example.com и *.example.com.
 */
function safeNext(): string | null {
  const raw = new URLSearchParams(window.location.search).get("next");
  if (!raw) return null;
  try {
    const url = new URL(raw);
    const parent = window.location.hostname.split(".").slice(1).join(".");
    const ours = parent.includes(".") && (url.hostname === parent || url.hostname.endsWith(`.${parent}`));
    return url.protocol === "https:" && ours ? url.href : null;
  } catch {
    return null;
  }
}

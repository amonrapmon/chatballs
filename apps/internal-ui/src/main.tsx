import React, { lazy, Suspense, useEffect, useState } from "react";
import ReactDOM from "react-dom/client";

import { Loader } from "@chatballs/ui";

import { App } from "./App";
import { closeServiceOAuthWindow } from "./features/integrations/services/oauthPopup";
import { surfaceForHost, type Surface } from "./surface";
import { TooltipHost } from "./shared/TooltipHost";
import "./styles";

const HelpCenterApp = lazy(() => import("./features/help-center/HelpCenterApp").then(
  (module) => ({ default: module.HelpCenterApp }),
));

const OperatorConsentPage = lazy(() => import("./features/operator-oauth/ConsentPage").then(
  (module) => ({ default: module.ConsentPage }),
));

const ProvisionConsentPage = lazy(() => import("./features/operator-oauth/ProvisionConsentPage").then(
  (module) => ({ default: module.ProvisionConsentPage }),
));

function SurfaceApp() {
  const [surface, setSurface] = useState<Surface>(() => surfaceForHost(
    window.location.hostname,
    import.meta.env.VITE_APP_HOST ?? "",
  ));

  useEffect(() => {
    if (surface !== "loading") return;
    fetch("/api/v1/help/", { headers: { Accept: "application/json" } })
      .then((response) => setSurface(response.ok ? "help" : "app"))
      .catch(() => setSurface("app"));
  }, [surface]);

  useEffect(() => {
    document.documentElement.classList.toggle("help-center-document", surface === "help");
  }, [surface]);

  if (surface === "loading") {
    return <main className="help-boot-loading"><Loader size={72} /></main>;
  }
  const consentOrganization = /^\/operator-oauth\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/consent\/$/
    .exec(window.location.pathname)?.[1];
  if (surface === "app" && consentOrganization) {
    return <Suspense fallback={<Loader size={72} />}><OperatorConsentPage organization={consentOrganization} /></Suspense>;
  }
  const provisionRequest = /^\/operator-provision\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/consent\/$/
    .exec(window.location.pathname)?.[1];
  if (surface === "app" && provisionRequest) {
    return <Suspense fallback={<Loader size={72} />}><ProvisionConsentPage id={provisionRequest} /></Suspense>;
  }
  return surface === "help"
    ? <Suspense fallback={<main className="help-boot-loading"><Loader size={72} /></main>}><HelpCenterApp /></Suspense>
    : <App />;
}

if (!closeServiceOAuthWindow()) {
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <SurfaceApp />
      <TooltipHost />
    </React.StrictMode>,
  );
}

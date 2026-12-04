import { buildTheme } from "@chatballs/ui";
import { Alert, Button, ConfigProvider } from "antd";
import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";

import { api, ApiError } from "../../api/client";
import { acceptServerLanguage, t } from "../../i18n";
import { applyAppearance, DEFAULT_ACCENT, subscribeToSystemTheme, systemThemeIsDark } from "../../shared/appearance";
import { LoadingState } from "../../shared/ui";
import type { AuthenticatedUser } from "../../types";
import { consentPage, scopeLabel, submitConsent, type Consent } from "./model";
import "./operator-oauth.css";

export function ConsentPage({ organization }: { organization: string }) {
  const [preview, setPreview] = useState<Consent | null>(null);
  const [identity, setIdentity] = useState<AuthenticatedUser | undefined>();
  const [error, setError] = useState<"login" | "request" | null>(null);
  const [callback, setCallback] = useState("");
  const [pending, setPending] = useState(false);
  const systemDark = useSyncExternalStore(subscribeToSystemTheme, systemThemeIsDark);
  const dark = identity?.uiTheme === "DARK" || ((identity?.uiTheme ?? "SYSTEM") === "SYSTEM" && systemDark);
  const accent = identity?.uiAccent || DEFAULT_ACCENT;
  useLayoutEffect(() => applyAppearance(dark, accent), [dark, accent]);
  useEffect(() => {
    const controller = new AbortController();
    void api<{ user?: AuthenticatedUser; language?: string }>("/api/v1/auth/session/", { signal: controller.signal })
      .then(auth => {
        if (controller.signal.aborted) return;
        setIdentity(auth.user);
        acceptServerLanguage(auth.user?.language || auth.language);
        return consentPage(organization, window.location.search, controller.signal)
          .then(result => { if (!controller.signal.aborted) setPreview(result); });
      }).catch((failure: unknown) => {
        if (!controller.signal.aborted) {
          setError(failure instanceof ApiError && failure.status === 401 ? "login" : "request");
        }
      });
    return () => controller.abort();
  }, [organization]);

  async function decide(decision: "allow" | "deny") {
    if (!preview || pending) return;
    setPending(true);
    setError(null);
    try {
      const result = await submitConsent(organization, preview.consent, decision);
      const target = new URL(result.callback);
      const safe = new URL(preview.callback);
      if (target.protocol !== "https:" || target.origin !== safe.origin || target.pathname !== safe.pathname
        || target.username || target.password || target.hash) throw new Error("invalid return URL");
      setCallback(target.href);
    } catch {
      setError("request");
    } finally {
      setPending(false);
    }
  }

  return <ConfigProvider theme={buildTheme(dark, accent)}>
    <main className="operator-oauth-consent">
      <article className="table-card operator-oauth-card">
        <h1>{t("operatorOAuth.consent")}</h1>
        {error && <Alert type="error" message={t(error === "login" ? "operatorOAuth.login" : "operatorOAuth.error")} />}
        {error === "login" && <a className="link" href="/">{t("operatorOAuth.signIn")}</a>}
        {!preview && !error && <LoadingState />}
        {preview && !callback && <>
          <h2>{preview.application} · {preview.organization}</h2>
          <p>{t("operatorOAuth.limits")}</p>
          <ul>{preview.scopes.map(scope => <li key={scope}>{scopeLabel(scope)}</li>)}</ul>
          <p>{t("operatorOAuth.redirects")}: <code>{preview.callback}</code></p>
          <div className="operator-oauth-actions">
            <Button type="primary" loading={pending} onClick={() => void decide("allow")}>{t("operatorOAuth.allow")}</Button>
            <Button disabled={pending} onClick={() => void decide("deny")}>{t("operatorOAuth.deny")}</Button>
          </div>
        </>}
        {callback && <a className="link" href={callback} rel="noreferrer">{t("operatorOAuth.return")}</a>}
      </article>
    </main>
  </ConfigProvider>;
}

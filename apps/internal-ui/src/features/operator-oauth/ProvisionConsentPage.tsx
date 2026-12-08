import { buildTheme } from "@chatballs/ui";
import { Alert, Button, ConfigProvider, Select } from "antd";
import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";

import { api, ApiError } from "../../api/client";
import { acceptServerLanguage, t } from "../../i18n";
import { applyAppearance, DEFAULT_ACCENT, subscribeToSystemTheme, systemThemeIsDark } from "../../shared/appearance";
import { LoadingState } from "../../shared/ui";
import type { AuthChallenge, AuthenticatedUser } from "../../types";
import { AuthLogin } from "../auth/AuthLogin";
import { AuthPasswordRecovery } from "../auth/AuthPasswordRecovery";
import { AuthTotpCode } from "../auth/AuthTotpCode";
import { scopeLabel, type OAuthScope } from "./model";
import "./operator-oauth.css";

type Offer = {
  installation: string;
  account: string;
  organizations: { id: string; name: string }[];
  callback: string;
  consent: string;
  scopes: OAuthScope[];
};

export function ProvisionConsentPage({ id }: { id: string }) {
  const [offer, setOffer] = useState<Offer | null>(null);
  const [organization, setOrganization] = useState<string>();
  const [identity, setIdentity] = useState<AuthenticatedUser>();
  const [problem, setProblem] = useState<"login" | "access" | "request" | null>(null);
  const [pending, setPending] = useState(false);
  const [step, setStep] = useState<"password" | "recovery" | AuthChallenge | null>(null);
  const [attempt, setAttempt] = useState(0);
  const path = `/api/v1/operator-provision/requests/${id}/`;
  const systemDark = useSyncExternalStore(subscribeToSystemTheme, systemThemeIsDark);
  const dark = identity?.uiTheme === "DARK" || ((identity?.uiTheme ?? "SYSTEM") === "SYSTEM" && systemDark);
  const accent = identity?.uiAccent || DEFAULT_ACCENT;
  useLayoutEffect(() => applyAppearance(dark, accent), [dark, accent]);

  useEffect(() => {
    const ctl = new AbortController();
    const options = { signal: ctl.signal };
    void api<{ user?: AuthenticatedUser; language?: string }>("/api/v1/auth/session/", options)
      .then(auth => {
        if (ctl.signal.aborted) return;
        setIdentity(auth.user);
        acceptServerLanguage(auth.user?.language || auth.language);
        return api<Offer>(path, options).then(preview => {
          if (ctl.signal.aborted) return;
          setOffer(preview);
          if (preview.organizations.length === 1) setOrganization(preview.organizations[0].id);
        });
      }).catch((failure: unknown) => {
        if (!ctl.signal.aborted) setProblem(failure instanceof ApiError && failure.status === 401 ? "login"
          : failure instanceof ApiError && failure.status === 403 ? "access" : "request");
      });
    return () => ctl.abort();
  }, [path, attempt]);

  function signIn() {
    setOffer(null);
    setOrganization(undefined);
    setStep("password");
  }

  function signedIn() {
    setStep(null);
    setProblem(null);
    setAttempt(value => value + 1);
  }

  async function decide(decision: "allow" | "deny") {
    if (!organization || !offer || pending) return;
    setPending(true);
    setProblem(null);
    try {
      const result = await api<{ callback: string }>(path, { method: "POST",
        body: JSON.stringify({ consent: offer.consent, decision, organization_id: organization }),
      });
      const safe = new URL(offer.callback);
      const target = new URL(result.callback);
      if (target.protocol !== "https:" || target.origin !== safe.origin || target.pathname !== safe.pathname
        || target.username || target.password || target.hash) throw new Error("invalid callback");
      window.location.assign(target.href);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) {
        setOffer(null);
        setProblem("login");
      } else setProblem(failure instanceof ApiError && failure.status === 403 ? "access" : "request");
    } finally { setPending(false); }
  }

  if (step === "password") return <AuthLogin onLogin={signedIn} onTotpChallenge={setStep} onRecover={() => setStep("recovery")} />;
  if (step === "recovery") return <AuthPasswordRecovery onBackToLogin={() => setStep("password")} />;
  if (step) return <AuthTotpCode challenge={step} onVerified={signedIn} />;

  return <ConfigProvider theme={buildTheme(dark, accent)}>
    <main className="operator-oauth-consent">
      <article className="table-card operator-oauth-card">
        <h1>{t("operatorOAuth.provisionTitle")}</h1>
        {problem && <Alert type="error" message={t(problem === "login" ? "operatorOAuth.login"
          : problem === "access" ? "operatorOAuth.provisionAccess" : "operatorOAuth.error")} />}
        {(problem === "login" || problem === "access") && <Button onClick={signIn}>{t("operatorOAuth.signIn")}</Button>}
        {!offer && !problem && <LoadingState />}
        {offer && <>
          <h2>{offer.installation}</h2>
          <p>{t("operatorOAuth.signedInAs")} <strong>{offer.account}</strong>
            {" "}<button type="button" className="link" onClick={signIn}>{t("operatorOAuth.switchAccount")}</button></p>
          <p>{t("operatorOAuth.provisionExplain")}</p>
          <Select aria-label={t("operatorOAuth.provisionOrganization")} placeholder={t("operatorOAuth.provisionOrganization")}
            value={organization} onChange={setOrganization}
            options={offer.organizations.map(value => ({ value: value.id, label: value.name }))} />
          <ul>{offer.scopes.map(scope => <li key={scope}>{scopeLabel(scope)}</li>)}</ul>
          <div className="operator-oauth-actions">
            <Button type="primary" loading={pending} disabled={!organization} onClick={() => void decide("allow")}>
              {t("operatorOAuth.provisionConfirm")}
            </Button>
            <Button disabled={!organization || pending} onClick={() => void decide("deny")}>{t("operatorOAuth.deny")}</Button>
          </div>
        </>}
      </article>
    </main>
  </ConfigProvider>;
}

import { api } from "../../api/client";
import { t } from "../../i18n";

export const scopeKeys = ["conversations:read", "messages:send", "conversations:realtime", "contacts:reference"] as const;
export type OAuthScope = typeof scopeKeys[number];
export type Application = {
  id: string; label: string; redirectUris: string[]; scopes: OAuthScope[]; enabled: boolean; revision: number;
};
export type Grant = { id: number; operator: string; authorizedAt: string | null; scopes: OAuthScope[] };
export type Connection = { id: string; label: string; authorizedAt: string | null };
export type Consent = {
  application: string; organization: string; scopes: OAuthScope[]; callback: string; consent: string;
  operator?: { name: string; email: string };
};

export const scopeLabel = (scope: OAuthScope) => t({
  "conversations:read": "operatorOAuth.read",
  "messages:send": "operatorOAuth.send",
  "conversations:realtime": "operatorOAuth.realtime",
  "contacts:reference": "operatorOAuth.contactReference",
}[scope] as "operatorOAuth.read" | "operatorOAuth.send" | "operatorOAuth.realtime");

export function formatDate(value: string) {
  return new Intl.DateTimeFormat(document.documentElement.lang || "ru", {
    dateStyle: "medium", timeStyle: "short",
  }).format(new Date(value));
}

const settingsPath = (org: string) => `/api/v1/organizations/${org}/settings/operator-oauth/`;
const browserPath = (org: string) => `/api/v1/operator-oauth/${org}/`;
const json = (method: string, value: unknown): RequestInit => ({ method, body: JSON.stringify(value) });

export const applications = (org: string, signal?: AbortSignal) =>
  api<{ items: Application[] }>(settingsPath(org), { signal });

export function saveApplication(org: string, draft: Omit<Application, "id" | "revision">, active: Application | null) {
  const url = settingsPath(org) + (active ? `${active.id}/` : "");
  return api<{ application: Application; secret?: string }>(
    url, json(active ? "PATCH" : "POST", active ? { ...draft, revision: active.revision } : draft),
  );
}

export const rotateApplication = (org: string, app: Application) =>
  api<{ application: Application; secret: string }>(
    `${settingsPath(org)}${app.id}/rotate/`, json("POST", { revision: app.revision }),
  );

export const applicationGrants = (org: string, id: string, signal?: AbortSignal) =>
  api<{ items: Grant[] }>(`${settingsPath(org)}${id}/grants/`, { signal });

export const revokeGrant = (org: string, id: string, grantId: number) =>
  api(`${settingsPath(org)}${id}/grants/${grantId}/revoke/`, json("POST", {}));

export const myConnections = (org: string, signal?: AbortSignal) =>
  api<{ items: Connection[] }>(`${browserPath(org)}connections/`, { signal });

export const revokeConnection = (org: string, application: string) =>
  api(`${browserPath(org)}connections/`, json("POST", { application }));

export const consentPage = (org: string, search: string, signal: AbortSignal) =>
  api<Consent>(`${browserPath(org)}authorize/${search}`, { signal });

export const submitConsent = (org: string, consent: string, decision: "allow" | "deny") =>
  api<{ callback: string }>(`${browserPath(org)}authorize/`, json("POST", { consent, decision }));

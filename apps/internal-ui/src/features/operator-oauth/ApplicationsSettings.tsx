import { Alert, Button, Modal, Popconfirm, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";

import { t } from "../../i18n";
import { LoadingState } from "../../shared/ui";
import { ApplicationEditor, OneTimeSecret, type Draft } from "./ApplicationEditor";
import {
  applicationGrants, applications, formatDate, revokeGrant, rotateApplication, saveApplication,
  scopeLabel, type Application, type Grant,
} from "./model";
import "./operator-oauth.css";

export function ApplicationsSettings({ organization }: { organization: string }) {
  const [items, setItems] = useState<Application[] | null>(null);
  const [editing, setEditing] = useState<Application | "new" | null>(null);
  const [rotating, setRotating] = useState<Application | null>(null);
  const [selected, setSelected] = useState<Application | null>(null);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback((signal?: AbortSignal) => {
    return applications(organization, signal).then(result => setItems(result.items));
  }, [organization]);
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).catch(() => { if (!controller.signal.aborted) setError(t("operatorOAuth.error")); });
    return () => controller.abort();
  }, [load]);

  async function change(action: () => Promise<{ secret?: string }>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await action();
      setEditing(null);
      setRotating(null);
      if (result.secret) setSecret(result.secret);
      await load();
    } catch {
      setError(t("operatorOAuth.error"));
    } finally {
      setBusy(false);
    }
  }

  return <div className="operator-oauth-grid">
    {error && <Alert type="error" message={error} showIcon />}
    <div className="operator-oauth-actions"><Button type="primary" onClick={() => setEditing("new")}>
      {t("operatorOAuth.create")}
    </Button></div>
    {!items && !error && <LoadingState />}
    {items?.length === 0 && <p className="settings-section-note">{t("operatorOAuth.empty")}</p>}
    {items?.map(app => <article key={app.id} className="table-card operator-oauth-card">
      <div className="operator-oauth-row">
        <h3>{app.label}</h3>
        <Tag color={app.enabled ? "success" : "default"}>{t(app.enabled ? "operatorOAuth.enabled" : "operatorOAuth.disabled")}</Tag>
      </div>
      <dl>
        <dt>{t("operatorOAuth.clientId")}</dt><dd><code>{app.id}</code></dd>
        <dt>{t("operatorOAuth.redirects")}</dt><dd>{app.redirectUris.map(uri => <div key={uri}><code>{uri}</code></div>)}</dd>
        <dt>{t("operatorOAuth.scopes")}</dt><dd>{app.scopes.map(scope => <div key={scope}>{scopeLabel(scope)}</div>)}</dd>
      </dl>
      <div className="operator-oauth-actions">
        <Button onClick={() => setEditing(app)}>{t("operatorOAuth.edit")}</Button>
        <Button onClick={() => setRotating(app)}>{t("operatorOAuth.rotate")}</Button>
        <Button onClick={() => setSelected(app)}>{t("operatorOAuth.active")}</Button>
      </div>
    </article>)}
    {editing && <ApplicationEditor app={editing === "new" ? null : editing} pending={busy}
      onCancel={() => { if (!busy) setEditing(null); }}
      onSave={draft => void change(() => saveApplication(organization, draft, editing === "new" ? null : editing))} />}
    {rotating && <Modal open title={t("operatorOAuth.rotate")} okText={t("operatorOAuth.rotate")} cancelText={t("common.cancel")}
      okButtonProps={{ danger: true }} confirmLoading={busy}
      onOk={() => void change(() => rotateApplication(organization, rotating))}
      onCancel={() => { if (!busy) setRotating(null); }}>
      <p>{t("operatorOAuth.rotateWarning")}</p>
    </Modal>}
    {secret && <OneTimeSecret secret={secret} onClose={() => setSecret("")} />}
    {selected && <Grants organization={organization} client={selected} onClose={() => setSelected(null)} />}
  </div>;
}

function Grants({ organization, client, onClose }: { organization: string; client: Application; onClose: () => void }) {
  const [items, setItems] = useState<Grant[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback((signal?: AbortSignal) => applicationGrants(organization, client.id, signal).then(result => setItems(result.items)),
    [organization, client.id]);
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).catch(() => {
      if (!controller.signal.aborted) setError(t("operatorOAuth.error"));
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [load]);
  async function revoke(id: number) {
    try {
      await revokeGrant(organization, client.id, id);
      await load();
    } catch {
      setError(t("operatorOAuth.error"));
    }
  }
  return <Modal open footer={null} onCancel={onClose} title={t("operatorOAuth.active")}>
    {error && <Alert type="error" message={error} />}
    {loading && <LoadingState />}
    {!loading && !items.length && <p>{t("operatorOAuth.noConnections")}</p>}
    {items.map(grant => <div key={grant.id} className="operator-oauth-row">
      <div><strong>{grant.operator}</strong>{grant.authorizedAt && <div>{formatDate(grant.authorizedAt)}</div>}
        <small>{grant.scopes.map(scopeLabel).join(" · ")}</small></div>
      <Popconfirm title={t("operatorOAuth.revokeWarning")} onConfirm={() => revoke(grant.id)}>
        <Button danger>{t("operatorOAuth.revoke")}</Button>
      </Popconfirm>
    </div>)}
  </Modal>;
}

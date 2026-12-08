import { Button, Checkbox, Form, Input, Modal } from "antd";
import { useState } from "react";

import { t } from "../../i18n";
import { scopeKeys, scopeLabel, type Application, type OAuthScope } from "./model";

export type Draft = Omit<Application, "id" | "revision">;

export function ApplicationEditor({ app, pending, onCancel, onSave }: {
  app: Application | null;
  pending: boolean;
  onCancel: () => void;
  onSave: (draft: Draft) => void;
}) {
  const [label, setLabel] = useState(app?.label ?? "");
  const [uris, setUris] = useState(app?.redirectUris.join("\n") ?? "");
  const [scopes, setScopes] = useState<OAuthScope[]>(app?.scopes ?? ["conversations:read"]);
  const [enabled, setEnabled] = useState(app?.enabled ?? true);
  const redirectUris = uris.split("\n").map(uri => uri.trim()).filter(Boolean);
  return (
    <Modal open onCancel={onCancel} title={t(app ? "operatorOAuth.edit" : "operatorOAuth.create")} footer={null}>
      <Form layout="vertical" onFinish={() => onSave({ label, scopes, redirectUris, enabled })}>
        <Form.Item label={t("operatorOAuth.name")} htmlFor="operator-app-label">
          <Input id="operator-app-label" value={label} maxLength={100} required onChange={event => setLabel(event.target.value)} />
        </Form.Item>
        <Form.Item label={t("operatorOAuth.redirects")} htmlFor="operator-app-redirects" extra={t("operatorOAuth.redirectHelp")}>
          <Input.TextArea id="operator-app-redirects" value={uris} rows={3} maxLength={5200}
            required onChange={event => setUris(event.target.value)} />
        </Form.Item>
        <fieldset className="operator-oauth-scopes">
          <legend>{t("operatorOAuth.scopes")}</legend>
          <Checkbox.Group value={scopes} onChange={(values: OAuthScope[]) => setScopes(values)}>
            {scopeKeys.map(scope => <Checkbox key={scope} value={scope}>{scopeLabel(scope)}</Checkbox>)}
          </Checkbox.Group>
        </fieldset>
        <Checkbox checked={enabled} onChange={event => setEnabled(event.target.checked)}>{t("operatorOAuth.enabled")}</Checkbox>
        {app && <p className="settings-section-note">{t("operatorOAuth.editWarning")}</p>}
        <div className="operator-oauth-actions">
          <Button onClick={onCancel} disabled={pending}>{t("common.cancel")}</Button>
          <Button htmlType="submit" type="primary" loading={pending}
            disabled={!label.trim() || !redirectUris.length || !scopes.length}>{t("common.save")}</Button>
        </div>
      </Form>
    </Modal>
  );
}

export function OneTimeSecret({ secret, onClose }: { secret: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return <Modal open title={t("operatorOAuth.secret")} onCancel={onClose}
    footer={<Button type="primary" onClick={onClose}>{t("operatorOAuth.acknowledge")}</Button>}>
    <p>{t("operatorOAuth.secretHelp")}</p>
    <div className="operator-oauth-actions">
      <Input value={secret} readOnly aria-label={t("operatorOAuth.secret")} autoComplete="off"
        onFocus={event => event.currentTarget.select()} />
      <Button onClick={() => void copy()}>{t(copied ? "operatorOAuth.copied" : "operatorOAuth.copy")}</Button>
    </div>
  </Modal>;
}

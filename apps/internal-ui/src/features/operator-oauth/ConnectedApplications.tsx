import { Alert, Button, Popconfirm } from "antd";
import { useEffect, useState } from "react";

import { t } from "../../i18n";
import { LoadingState } from "../../shared/ui";
import { formatDate, myConnections, revokeConnection, type Connection } from "./model";
import "./operator-oauth.css";

export function ConnectedApplications({ organization }: { organization: string }) {
  const [items, setItems] = useState<Connection[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void myConnections(organization, controller.signal).then(result => setItems(result.items)).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, [organization]);

  async function revoke(id: string) {
    setError(false);
    try {
      await revokeConnection(organization, id);
      setItems((await myConnections(organization)).items);
    } catch {
      setError(true);
    }
  }

  return <section className="profile-card operator-oauth-grid">
    <h3>{t("operatorOAuth.connections")}</h3>
    {error && <Alert type="error" message={t("operatorOAuth.error")} />}
    {!items && !error && <LoadingState />}
    {items?.length === 0 && <p>{t("operatorOAuth.noConnections")}</p>}
    {items?.map(item => <div className="operator-oauth-row" key={item.id}>
      <div><strong>{item.label}</strong>{item.authorizedAt && <div>{formatDate(item.authorizedAt)}</div>}</div>
      <Popconfirm title={t("operatorOAuth.revokeWarning")} onConfirm={() => revoke(item.id)}>
        <Button danger>{t("operatorOAuth.revoke")}</Button>
      </Popconfirm>
    </div>)}
  </section>;
}

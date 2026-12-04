import { Modal } from "antd";
import { helpArticleUrl } from "../../shared/help";
import { Icon } from "../../shared/icons";
import { FormField, SelectField } from "../../shared/form-controls";
import { Button } from "../../shared/ui-controls";
import { EmailFields } from "./EmailFields";
import { AI_PROVIDER_ORDER, CONNECTOR_SERVICE_OPTIONS, type AiProvider, type Integration, type IntegrationKind, type IntegrationProvider } from "./model";
import { t } from "../../i18n";
import { ConnectionRouteFields } from "./ConnectionRouteFields";
import { ConnectorOptions, VkMirrorOption } from "./ConnectorOptions";
import { useIntegrationForm } from "./useIntegrationForm";
import { SchemaFields } from "./services/connect/SchemaFields";
import { GREEN_API_FIELDS } from "./greenApiFields";
import { ProviderConnectionHeader } from "./provider-cards/ProviderConnectionHeader";

export function IntegrationForm({ initial, kind, allowedProviders, title, onClose, onSaved, selectedProvider, providerInfo }: {
  initial: Integration | null; kind: IntegrationKind; allowedProviders?: readonly IntegrationProvider[]; title?: string;
  onClose: () => void; onSaved: () => void; selectedProvider?: AiProvider; providerInfo?: Integration;
}) {
  const { isEdit, options, provider, setProvider, name, setName, secret, setSecret, sourceId, setSourceId, baseUrl, setBaseUrl, defaultModel, setDefaultModel, transcriptionModel, setTranscriptionModel, proxyUrl, setProxyUrl, allowedOrigins, setAllowedOrigins, emailConfig, setEmailConfig, channelId, setChannelId, groupId, setGroupId, isNotifier, setIsNotifier, submitting, error, copied, meta, isMessenger, isWeb, isEmail, isDemo, isConnector, connectorService, setConnectorService, connectorSettings, setConnectorSettings, vkMirrorEnabled, setVkMirrorEnabled, isGreenApi, greenApiValues, setGreenApiField, lockedPlatform, pendingConnectorId, isGateway, widgetSnippet, copySnippet, badOrigin, ready, submit } = useIntegrationForm({ initial, kind, allowedProviders, selectedProvider, onSaved });
  const aiProvider = AI_PROVIDER_ORDER.find(option => option === provider);

  return (
    <Modal open title={title ?? (isEdit ? t("settings.edit_integration") : t("settings.new_integration"))} onCancel={onClose} footer={null} destroyOnClose>
      <div className="integration-form">
        {aiProvider ? (
          <ProviderConnectionHeader provider={aiProvider} integration={providerInfo ?? initial ?? undefined} />
        ) : isEdit || options.length === 1 ? (
          <FormField label={t("settings.type")} value={meta.label} />
        ) : (
          <SelectField label={t("settings.type")} value={provider} onChange={(value) => setProvider(value as IntegrationProvider)} options={options} />
        )}
        {meta.helpSlug && (
          <a className="link is-muted has-icon integration-form-help" href={helpArticleUrl(meta.helpSlug)} target="_blank" rel="noopener noreferrer">
            {t("settings.how_to_connect")}
            <Icon name="external" size={13} strokeWidth={2.2} />
          </a>
        )}
        <FormField label={t("common.title")} value={name} onChange={setName}
          placeholder={isConnector ? t("settings.connector_title_placeholder") : isEmail ? t("settings.e_g_support_mailbox") : aiProvider
            ? t("settings.e_g_provider_primary", { provider: meta.label }) : ""} />
        {isGateway && <FormField label={t("settings.source_id")} value={sourceId} onChange={setSourceId} placeholder="tg-studio-main" />}
        {isEmail && <EmailFields value={emailConfig} onChange={setEmailConfig} />}
        {meta.testable && (
          <FormField
            label={meta.secretLabel}
            value={secret}
            onChange={setSecret}
            type="password"
            placeholder={isEdit ? t("settings.leave_empty_keep_unchanged") : ""}
          />
        )}
        {isEmail && !isEdit && (
          <div className="integration-form-hint">{t("settings.gmail_yandex_use_app_password")}</div>
        )}
        {isDemo && <div className="integration-form-hint">{t("settings.answers_from_agent_s_knowledge")}</div>}
        {isConnector && <>
          <div className="integration-form-hint">{t("settings.connector_intro")}</div>
          <SelectField label={t("settings.connector_service")} value={connectorService} onChange={setConnectorService} options={CONNECTOR_SERVICE_OPTIONS} />
          {connectorService && <div className="integration-form-hint" role="note">
            {connectorService === "custom_adapter" ? t("settings.connector_custom_help") : t("settings.connector_green_api_help")}
            {" "}{t("settings.connector_setup_note")}
          </div>}
          <ConnectorOptions value={connectorSettings} onChange={setConnectorSettings} disabled={submitting} />
        </>}
        {isGreenApi && <>
          <SchemaFields
            fields={GREEN_API_FIELDS}
            values={{ ...greenApiValues }}
            errors={{}}
            disabled={submitting}
            onChange={setGreenApiField}
          />
          <div className="integration-form-hint" role="note">
            При сохранении Chatballs зарегистрирует инстанс в адаптере и сам настроит webhook через GREEN API. Применение настроек у провайдера может занять до 5 минут.
          </div>
          {initial?.config.callbackUrl && (
            <FormField label="Webhook URL" value={initial.config.callbackUrl} disabled mono />
          )}
          {pendingConnectorId && (
            <div className="integration-form-hint" role="status">
              Подключение #{pendingConnectorId} создано. Повторное сохранение продолжит настройку без создания дубликата.
            </div>
          )}
        </>}
        {lockedPlatform && <div className="integration-form-error">
          Для смены мессенджера создайте новое подключение, чтобы сохранить маршруты существующих диалогов.
        </div>}
        {!isEmail && !isWeb && !isDemo && !isConnector && <FormField label="Base URL" value={baseUrl} onChange={setBaseUrl} placeholder={meta.defaultBaseUrl || "—"} />}
        {isWeb && (
          <>
            <FormField
              label={t("settings.allowed_domains")}
              value={allowedOrigins}
              onChange={setAllowedOrigins}
              error={badOrigin && t("settings.unclear_domain", { domain: badOrigin })}
              placeholder={t("settings.example_com_example_com_comma")}
            />
            <div className="integration-form-hint">{t("settings.sites_where_widget_may_open")}</div>
          </>
        )}
        {!isGateway && !isWeb && !isEmail && !isDemo && !isConnector && (
          <>
            <FormField label={t("settings.proxy")} value={proxyUrl} onChange={setProxyUrl} placeholder={t("settings.http_host_port_or_socks5")} />
            <div className="integration-form-hint">{t("settings.proxy_password_never_returned_dots")}</div>
          </>
        )}
        {meta.hasModel && (
          <FormField label={t("settings.default_model")} value={defaultModel} onChange={setDefaultModel} placeholder={meta.defaultModel ?? (provider === "OPENROUTER" ? "anthropic/claude-sonnet-4.6" : "")} />
        )}
        {meta.hasModel && !isDemo && (
          <FormField label={t("settings.voice_transcription_model")} value={transcriptionModel} onChange={setTranscriptionModel} placeholder="whisper-1" />
        )}
        {initial && !isGateway && initial.config.botUsername && (
          <FormField label={t("settings.bot")} value={`${initial.config.botName || initial.config.botUsername}${initial.config.botUsername ? ` · @${initial.config.botUsername}` : ""}${initial.config.botId ? ` · id ${initial.config.botId}` : ""}`} />
        )}
        {isMessenger && !isGateway && !isWeb && !isEmail && !isConnector && (
          <label className="integration-notifier-toggle">
            <input type="checkbox" checked={isNotifier} onChange={(event) => setIsNotifier(event.target.checked)} />{t("settings.notification_bot_operators_service_bot")}</label>
        )}
        {provider === "VK" && !isNotifier && (
          <VkMirrorOption enabled={vkMirrorEnabled} onChange={setVkMirrorEnabled} disabled={submitting} />
        )}
        {isMessenger && (isGateway || isConnector || !isNotifier) && (
          <ConnectionRouteFields initial={initial} channelId={channelId} onChannel={setChannelId} groupId={groupId} onGroup={setGroupId} />
        )}
        {widgetSnippet && (
          <div className="integration-snippet">
            <FormField label={t("settings.embed_snippet_site")} mono value={widgetSnippet} />
            <Button variant="secondary" icon={copied ? "check" : "copy"} iconSize={15} onClick={() => void copySnippet()}>
              {copied ? t("common.copied") : t("common.copy")}
            </Button>
          </div>
        )}
        {error && <div className="integration-form-error">{error}</div>}
        <div className="integration-form-actions">
          <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" disabled={!ready || submitting} onClick={submit}>{submitting ? t("ai.saving") : t("common.save")}</Button>
        </div>
      </div>
    </Modal>
  );
}

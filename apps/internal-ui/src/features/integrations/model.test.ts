import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

describe("webWidgetSnippet", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("builds the embed snippet from the current origin and channel code", async () => {
    vi.stubGlobal("window", { location: { origin: "https://chatballs.example.com" } });
    const { webWidgetSnippet } = await import("./model");

    expect(webWidgetSnippet("wgt_demo")).toBe(
      `<script src="https://chatballs.example.com/chat-widget.js" data-widget-key="wgt_demo" async></script>`,
    );
  });

  it("follows whatever origin serves the page (one image, any domain)", async () => {
    vi.stubGlobal("window", { location: { origin: "https://acme.test" } });
    const { webWidgetSnippet } = await import("./model");

    expect(webWidgetSnippet("wgt_acme")).toBe(
      `<script src="https://acme.test/chat-widget.js" data-widget-key="wgt_acme" async></script>`,
    );
  });

  it("uses the origin verbatim with a custom port", async () => {
    vi.stubGlobal("window", { location: { origin: "https://chatballs.example.com:8443" } });
    const { webWidgetSnippet } = await import("./model");

    expect(webWidgetSnippet("wgt_demo")).toBe(
      `<script src="https://chatballs.example.com:8443/chat-widget.js" data-widget-key="wgt_demo" async></script>`,
    );
  });
});

describe("parseAllowedOrigins", () => {
  it("splits on commas, semicolons and newlines and trims each entry", async () => {
    const { parseAllowedOrigins } = await import("./model");

    expect(parseAllowedOrigins(` example.com ,
*.example.com; shop.example `)).toEqual([
      "example.com",
      "*.example.com",
      "shop.example",
    ]);
  });

  it("drops empty entries, trailing slashes and case-insensitive duplicates", async () => {
    const { parseAllowedOrigins } = await import("./model");

    expect(parseAllowedOrigins("example.com/, ,, EXAMPLE.COM, example.com")).toEqual(["example.com"]);
  });

  it("returns an empty list for blank input so the form can require a domain", async () => {
    const { parseAllowedOrigins } = await import("./model");

    expect(parseAllowedOrigins(`
  `)).toEqual([]);
  });
});

describe("invalidAllowedOrigin", () => {
  it("accepts the three forms origin_allowed understands", async () => {
    const { invalidAllowedOrigin } = await import("./model");

    expect(
      invalidAllowedOrigin(["example.com", "*.example.com", "https://app.example.com", "localhost:5173"]),
    ).toBeUndefined();
  });

  it("reports the first entry that is not a domain", async () => {
    const { invalidAllowedOrigin } = await import("./model");

    expect(invalidAllowedOrigin(["example.com", "https://example.com/chat"])).toBe("https://example.com/chat");
    expect(invalidAllowedOrigin(["не домен"])).toBe("не домен");
  });
});

describe("integration provider compatibility", () => {
  it("provides safe metadata for existing Gateway connections", async () => {
    const { PROVIDERS } = await import("./model");

    expect(PROVIDERS.GATEWAY).toMatchObject({
      label: "Gateway",
      kind: "MESSENGER",
      hasModel: false,
      testable: true,
      checkable: true,
      configurableInUi: true,
    });
    expect(PROVIDERS.GATEWAY.helpSlug).toBeUndefined();
  });

  it("keeps non-configurable providers out of creation options", async () => {
    const { providerOptions } = await import("./model");

    expect(providerOptions("MESSENGER").map(([provider]) => provider)).toEqual([
      "MAX",
      "TELEGRAM",
      "VK",
      "WEB",
      "EMAIL",
      "API_CONNECTOR",
      "GATEWAY",
    ]);
    expect(providerOptions("LLM_PROVIDER").map(([provider]) => provider)).toEqual([
      "CHATROUTER",
      "OPENAI",
      "OPENROUTER",
      "ANTHROPIC",
      "GEMINI",
      "GROQ",
      "CUSTOM",
      "DEMO",
    ]);
  });

  it("keeps Gateway configurable and checkable while preserving existing providers", async () => {
    const { isProviderConfigurable, PROVIDERS } = await import("./model");

    expect(isProviderConfigurable("GATEWAY")).toBe(true);
    expect(PROVIDERS.GATEWAY.checkable).toBe(true);
    for (const provider of ["MAX", "TELEGRAM", "VK", "WEB", "EMAIL"] as const) {
      expect(isProviderConfigurable(provider)).toBe(true);
      expect(PROVIDERS[provider].checkable).toBe(true);
    }
  });

  it("builds the complete Gateway config for create and edit", async () => {
    const { gatewayConfigPayload } = await import("./model");

    expect(gatewayConfigPayload(" tg-studio-main ", " https://gateway.example/ ")).toEqual({
      sourceId: "tg-studio-main",
      baseUrl: "https://gateway.example/",
    });
  });
});

// Гарантия отсутствия build-time привязки: сниппет выводится от текущего origin в
// рантайме, поэтому один frontend-образ работает на любом домене без пересборки
// (ADR-CHATBALLS-0028 §10).

it("keeps group edits on the independent route when selecting an agent", async () => {
  const { connectionGroupSettings } = await import("./model");
  const independent = { channel: { id: 7, code: "independent", name: "Web", hasAgent: false } };
  expect(connectionGroupSettings(null, "", "3")).toEqual({ groupId: 3 });
  expect(connectionGroupSettings(independent, "7", "3")).toEqual({ groupId: 3 });
  expect(connectionGroupSettings(independent, "12", "3")).toEqual({});
  expect(connectionGroupSettings({ channel: { ...independent.channel, hasAgent: true } }, "7", "3")).toEqual({});
});

describe("API Connector integration registration", () => {
  it("is a native connection provider and not a fake connectivity check", async () => {
    vi.resetModules();
    const { setPreLoginLanguage } = await import("../../i18n");
    setPreLoginLanguage("ru");
    const { PROVIDERS } = await import("./model");
    expect(PROVIDERS.API_CONNECTOR).toMatchObject({
      label: "Сторонний сервис (API)",
      kind: "MESSENGER",
      testable: false,
      checkable: false,
    });
  });

  it("has a stable label for conversations and agent connection cards", async () => {
    const { providerKey, providerLabel } = await import("../../shared/providers");
    expect(providerKey("API_CONNECTOR")).toBe("API_CONNECTOR");
    expect(providerLabel("API_CONNECTOR")).toBe("Сторонний сервис (API)");
  });
});


describe("connector service selector", () => {
  it("offers Green API variants and a custom adapter with no credentials", async () => {
    vi.resetModules();
    const { setPreLoginLanguage } = await import("../../i18n");
    setPreLoginLanguage("ru");
    const { CONNECTOR_SERVICE_OPTIONS, connectorServiceLabel } = await import("./model");
    expect(CONNECTOR_SERVICE_OPTIONS.map(([value]) => value)).toEqual([
      "", "green_api_max", "green_api_telegram", "green_api_whatsapp", "custom_adapter",
    ]);
    expect(connectorServiceLabel("green_api_max")).toBe("Green API (MAX)");
    expect(connectorServiceLabel("green_api_telegram")).toBe("Green API (Telegram)");
    expect(connectorServiceLabel("green_api_whatsapp")).toBe("Green API (WhatsApp)");
    expect(connectorServiceLabel("custom_adapter")).toBe("Свой адаптер (API)");
  });
});

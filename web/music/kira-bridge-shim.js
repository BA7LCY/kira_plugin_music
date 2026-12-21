(() => {
  "use strict";

  const FALLBACK_PLUGIN_ID = "kira_plugin_music";
  const i18nCache = new Map();
  let messages = {};
  let currentContext = {
    pluginId: FALLBACK_PLUGIN_ID,
    pageRoute: "music",
    isDark: false,
    locale: "zh-CN",
  };
  let readyPromise = null;

  function mapLocale(locale) {
    const value = String(locale || "").toLowerCase();
    if (value.startsWith("en")) return "en-US";
    return "zh-CN";
  }

  function normalizeContext(context) {
    const source = context || {};
    return {
      ...source,
      pluginId: source.pluginId || FALLBACK_PLUGIN_ID,
      pageRoute: source.pageRoute || "music",
      locale: mapLocale(source.locale || document.documentElement.lang),
      isDark: Boolean(source.isDark),
    };
  }

  function lookup(target, path) {
    return path.split(".").reduce((value, key) => {
      if (value && typeof value === "object" && key in value) return value[key];
      return undefined;
    }, target);
  }

  async function loadI18n(locale) {
    if (i18nCache.has(locale)) {
      messages = i18nCache.get(locale);
      return;
    }
    try {
      const base = window.location.href.endsWith("/")
        ? window.location.href
        : window.location.href + "/";
      const response = await fetch(new URL(`i18n/${locale}.json`, base), {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      i18nCache.set(locale, data);
      messages = data;
    } catch (error) {
      console.warn("[kira_plugin_music] 加载界面文案失败", locale, error);
      messages = {};
    }
  }

  function waitForBridgeScript() {
    if (window.PluginPageContext) return Promise.resolve();
    return new Promise((resolve) => {
      if (document.readyState === "complete") {
        resolve();
        return;
      }
      window.addEventListener("load", resolve, { once: true });
    });
  }

  async function ready() {
    if (!readyPromise) {
      readyPromise = (async () => {
        await waitForBridgeScript();
        let context = {};
        if (window.PluginPageContext) {
          try {
            context = await window.PluginPageContext.ready();
          } catch (error) {
            console.warn("[kira_plugin_music] 读取插件页面上下文失败", error);
            try {
              context = window.PluginPageContext.getContext?.() || {};
            } catch (ignored) {
              context = {};
            }
          }
        }
        currentContext = normalizeContext(context);
        await loadI18n(currentContext.locale);
        return currentContext;
      })();
    }
    return readyPromise;
  }

  function getContext() {
    return currentContext;
  }

  function getLocale() {
    return currentContext.locale;
  }

  function t(key, fallback) {
    const value = lookup(messages, key);
    if (typeof value === "string") return value;
    return fallback === undefined ? key : fallback;
  }

  function onContext(handler) {
    if (typeof handler !== "function" || !window.PluginPageContext) {
      return () => {};
    }
    return window.PluginPageContext.onContext(async (context) => {
      currentContext = normalizeContext(context);
      await loadI18n(currentContext.locale);
      handler(currentContext);
    });
  }

  function apiUrl(endpoint, params) {
    const base = `/api/plugin/${encodeURIComponent(
      currentContext.pluginId || FALLBACK_PLUGIN_ID,
    )}/${String(endpoint).replace(/^\/+/, "")}`;
    const url = new URL(base, window.location.origin);
    if (params) {
      for (const [key, value] of Object.entries(params)) {
        if (value === undefined || value === null) continue;
        url.searchParams.append(key, String(value));
      }
    }
    return url.toString();
  }

  async function parseResponse(response) {
    let data = null;
    let invalidJson = false;
    try {
      data = await response.json();
    } catch (error) {
      invalidJson = true;
    }
    if (!response.ok || invalidJson || (data && data.status === "error")) {
      const message =
        (data && (data.message || data.detail)) ||
        (invalidJson
          ? `响应不是有效的 JSON（HTTP ${response.status}）`
          : `请求失败（HTTP ${response.status}）`);
      throw new Error(
        typeof message === "string" ? message : JSON.stringify(message),
      );
    }
    return data;
  }

  async function apiGet(endpoint, params) {
    const response = await fetch(apiUrl(endpoint, params || {}), {
      method: "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    return parseResponse(response);
  }

  async function apiPost(endpoint, body) {
    const response = await fetch(apiUrl(endpoint), {
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body ?? {}),
    });
    return parseResponse(response);
  }

  window.KiraPluginBridge = {
    ready,
    getContext,
    getLocale,
    t,
    onContext,
    apiGet,
    apiPost,
  };
})();

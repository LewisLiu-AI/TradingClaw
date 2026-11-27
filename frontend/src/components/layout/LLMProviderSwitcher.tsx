import { useTranslation } from "react-i18next";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bot, Check, ChevronUp, Loader2, Settings as SettingsIcon } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError, type LLMProviderOption, type LLMSettings } from "@/lib/api";
import { cn } from "@/lib/utils";

// Providers that only accept streaming chat requests (they reject non-stream
// POST /chat/completions with HTTP 400). Switching to one of them turns
// VIBE_TRADING_LLM_FORCE_STREAMING on so .invoke() routes through the stream
// endpoint; switching away turns it off again.
const STREAM_ONLY_PROVIDERS = new Set(["workbuddy"]);

// Approximate popover width in px — wide enough for provider labels plus the
// inline model/key form without wrapping.
const MENU_WIDTH = 272;

interface MenuStyle {
  left: number;
  bottom: number;
  width: number;
}

// ---------------------------------------------------------------------------
// Sidebar quick switcher for the LLM provider. Lists every provider served by
// GET /settings/llm, lets the user pick one, optionally override the model and
// paste an API key (blank = keep the stored key), and applies the switch via
// PUT /settings/llm — the same runtime mechanism as the Settings page, so the
// next agent attempt picks it up without a restart. Full tuning (temperature,
// timeouts, base URL overrides) stays on /settings.
//
// Positioning copies LanguageSwitcher: the menu uses `position: fixed`
// anchored above the trigger so ancestor overflow clipping never hides it.
// ---------------------------------------------------------------------------
export function LLMProviderSwitcher({ collapsed = false }: { collapsed?: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [settings, setSettings] = useState<LLMSettings | null>(null);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<LLMProviderOption | null>(null);
  const [modelName, setModelName] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [switching, setSwitching] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const [menuStyle, setMenuStyle] = useState<MenuStyle | null>(null);

  const load = useCallback(() => {
    // Silent on failure: the sidebar renders on every page, and an
    // unreachable/unauthorised backend should not toast-spam navigation.
    api
      .getLLMSettings()
      .then(setSettings)
      .catch(() => setSettings(null));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent | TouchEvent) => {
      if (
        triggerRef.current &&
        !triggerRef.current.contains(e.target as Node) &&
        !(e.target as HTMLElement).closest?.("[data-llm-menu]")
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("touchstart", onClick, { passive: true });
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("touchstart", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    if (!open || !triggerRef.current) return;
    const place = () => {
      const r = triggerRef.current?.getBoundingClientRect();
      if (!r) return;
      const gap = 4;
      const maxLeft = window.innerWidth - MENU_WIDTH - 8;
      const minLeft = 8;
      const left = Math.max(minLeft, Math.min(maxLeft, r.left));
      setMenuStyle({
        left,
        bottom: window.innerHeight - r.top + gap,
        width: MENU_WIDTH,
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  const pick = (provider: LLMProviderOption) => {
    if (!settings || provider.name === settings.provider || switching) return;
    setSelected(provider);
    setModelName(provider.default_model);
    setApiKey("");
  };

  const applySwitch = async () => {
    if (!settings || !selected || switching) return;
    setSwitching(true);
    try {
      const updated = await api.updateLLMSettings({
        provider: selected.name,
        model_name: modelName.trim() || selected.default_model,
        base_url: selected.default_base_url,
        api_key: apiKey.trim() || undefined,
        temperature: settings.temperature,
        timeout_seconds: settings.timeout_seconds,
        max_retries: settings.max_retries,
        reasoning_effort: settings.reasoning_effort || undefined,
        force_streaming: STREAM_ONLY_PROVIDERS.has(selected.name),
      });
      setSettings(updated);
      toast.success(t("llmSwitcher.success", { provider: selected.label }));
      setSelected(null);
      setOpen(false);
    } catch (err) {
      const detail = err instanceof ApiError ? err.message : "";
      toast.error(detail ? `${t("llmSwitcher.failed")}: ${detail}` : t("llmSwitcher.failed"));
    } finally {
      setSwitching(false);
    }
  };

  const currentProvider = settings
    ? settings.providers.find((p) => p.name === settings.provider)
    : undefined;
  const label = settings ? settings.model_name || currentProvider?.label : undefined;

  return (
    <div>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("llmSwitcher.label")}
        title={label ? `${currentProvider?.label ?? ""} · ${label}` : t("llmSwitcher.label")}
        className={cn(
          "flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors",
          collapsed ? "p-1.5 rounded" : "",
        )}
      >
        <Bot className="h-3.5 w-3.5 shrink-0" />
        {!collapsed && (
          <>
            <span className="whitespace-nowrap overflow-hidden text-ellipsis max-w-[150px]">
              {label ?? t("llmSwitcher.label")}
            </span>
            <ChevronUp className={cn("h-3 w-3 shrink-0 transition-transform", open && "rotate-180")} />
          </>
        )}
      </button>
      {open && menuStyle && (
        <div
          data-llm-menu
          aria-label={t("llmSwitcher.label")}
          style={{
            position: "fixed",
            left: menuStyle.left,
            bottom: menuStyle.bottom,
            width: menuStyle.width,
            zIndex: 60,
          }}
          className="rounded-md border border-border bg-popover shadow-lg ring-1 ring-black/5 p-1"
        >
          {settings?.providers.map((provider) => {
            const active = provider.name === settings.provider;
            const picked = selected?.name === provider.name;
            return (
              <div key={provider.name}>
                <button
                  type="button"
                  onClick={() => pick(provider)}
                  disabled={active || switching}
                  aria-current={active || undefined}
                  className={cn(
                    "w-full flex items-center gap-2 px-2.5 py-1.5 text-xs hover:bg-muted hover:text-foreground transition-colors rounded-sm",
                    (active || switching) && "cursor-default",
                  )}
                >
                  <span className="flex-1 text-start whitespace-nowrap">{provider.label}</span>
                  {!active && (
                    <span className="text-[10px] text-muted-foreground whitespace-nowrap">
                      {provider.default_model}
                    </span>
                  )}
                  {active && <Check className="h-3 w-3 shrink-0" />}
                </button>
                {picked && (
                  <div className="px-2.5 pb-2 pt-1 space-y-1.5 border-b border-border/60 mb-1">
                    <input
                      type="text"
                      value={modelName}
                      onChange={(e) => setModelName(e.target.value)}
                      placeholder={provider.default_model}
                      aria-label={t("llmSwitcher.model")}
                      className="w-full rounded-md border bg-background px-2 py-1.5 text-xs outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/20"
                    />
                    {provider.api_key_required && provider.auth_type === "api_key" && (
                      <input
                        type="password"
                        value={apiKey}
                        onChange={(e) => setApiKey(e.target.value)}
                        placeholder={t("llmSwitcher.apiKeyPlaceholder")}
                        aria-label={t("llmSwitcher.apiKey")}
                        className="w-full rounded-md border bg-background px-2 py-1.5 text-xs outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/20"
                      />
                    )}
                    <div className="flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setSelected(null)}
                        disabled={switching}
                        className="rounded-md border px-2 py-1 text-xs text-muted-foreground hover:bg-muted"
                      >
                        {t("llmSwitcher.cancel")}
                      </button>
                      <button
                        type="button"
                        onClick={applySwitch}
                        disabled={switching}
                        className="rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-60 flex items-center gap-1"
                      >
                        {switching && <Loader2 className="h-3 w-3 animate-spin" />}
                        {t("llmSwitcher.switch")}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          }) ?? (
            <p className="px-2.5 py-2 text-xs text-muted-foreground">{t("llmSwitcher.unavailable")}</p>
          )}
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              navigate("/settings");
            }}
            className="w-full flex items-center gap-2 px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground transition-colors rounded-sm"
          >
            <SettingsIcon className="h-3 w-3 shrink-0" />
            <span className="flex-1 text-start whitespace-nowrap">{t("llmSwitcher.manage")}</span>
          </button>
        </div>
      )}
    </div>
  );
}

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { LLMProviderSwitcher } from "../LLMProviderSwitcher";

const apiMock = vi.hoisted(() => ({
  getLLMSettings: vi.fn(),
  updateLLMSettings: vi.fn(),
}));

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: apiMock,
    isAuthRequiredError: vi.fn(() => false),
  };
});

function settingsFixture(provider = "deepseek") {
  return {
    provider,
    model_name: provider === "deepseek" ? "deepseek-v4-pro" : "deepseek-v4.1-flash",
    base_url:
      provider === "deepseek"
        ? "https://api.deepseek.com/v1"
        : "https://copilot.tencent.com/v2",
    api_key_env: provider === "deepseek" ? "DEEPSEEK_API_KEY" : "WORKBUDDY_API_KEY",
    api_key_configured: true,
    api_key_hint: null,
    api_key_required: true,
    temperature: 0.1,
    timeout_seconds: 120,
    max_retries: 2,
    reasoning_effort: "",
    force_streaming: provider !== "deepseek",
    sse_timeout_seconds: 300,
    env_path: "agent/.env",
    providers: [
      {
        name: "deepseek",
        label: "DeepSeek",
        api_key_env: "DEEPSEEK_API_KEY",
        base_url_env: "DEEPSEEK_BASE_URL",
        default_model: "deepseek-v4-pro",
        default_base_url: "https://api.deepseek.com/v1",
        api_key_required: true,
        auth_type: "api_key",
      },
      {
        name: "workbuddy",
        label: "WorkBuddy Gateway",
        api_key_env: "WORKBUDDY_API_KEY",
        base_url_env: "WORKBUDDY_BASE_URL",
        default_model: "deepseek-v4.1-flash",
        default_base_url: "https://copilot.tencent.com/v2",
        api_key_required: true,
        auth_type: "api_key",
      },
    ],
  };
}

function renderSwitcher() {
  return render(
    <MemoryRouter>
      <LLMProviderSwitcher />
    </MemoryRouter>,
  );
}

async function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "LLM Provider" }));
  await screen.findByRole("button", { name: /WorkBuddy Gateway/ });
}

beforeEach(() => {
  apiMock.getLLMSettings.mockReset();
  apiMock.updateLLMSettings.mockReset();
  apiMock.getLLMSettings.mockResolvedValue(settingsFixture());
  apiMock.updateLLMSettings.mockImplementation((payload) =>
    Promise.resolve(settingsFixture(payload.provider)),
  );
});

test("renders the current provider model in the trigger", async () => {
  renderSwitcher();
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "LLM Provider" })).toHaveTextContent(
      "deepseek-v4-pro",
    );
  });
});

test("switches to workbuddy with force_streaming enabled and merged fields", async () => {
  renderSwitcher();
  await openMenu();

  fireEvent.click(screen.getByRole("button", { name: /WorkBuddy Gateway/ }));

  const modelInput = await screen.findByLabelText("Model");
  expect(modelInput).toHaveValue("deepseek-v4.1-flash");
  const keyInput = screen.getByLabelText("API Key");
  fireEvent.change(keyInput, { target: { value: "ck-test-key" } });

  fireEvent.click(screen.getByRole("button", { name: "Switch" }));

  await waitFor(() => {
    expect(apiMock.updateLLMSettings).toHaveBeenCalledTimes(1);
  });
  expect(apiMock.updateLLMSettings).toHaveBeenCalledWith({
    provider: "workbuddy",
    model_name: "deepseek-v4.1-flash",
    base_url: "https://copilot.tencent.com/v2",
    api_key: "ck-test-key",
    temperature: 0.1,
    timeout_seconds: 120,
    max_retries: 2,
    reasoning_effort: undefined,
    force_streaming: true,
  });
});

test("switching back to deepseek disables force_streaming and omits the key", async () => {
  apiMock.getLLMSettings.mockResolvedValue(settingsFixture("workbuddy"));
  renderSwitcher();
  await openMenu();

  fireEvent.click(screen.getByRole("button", { name: /^DeepSeek/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Switch" }));

  await waitFor(() => {
    expect(apiMock.updateLLMSettings).toHaveBeenCalledTimes(1);
  });
  expect(apiMock.updateLLMSettings).toHaveBeenCalledWith(
    expect.objectContaining({
      provider: "deepseek",
      model_name: "deepseek-v4-pro",
      base_url: "https://api.deepseek.com/v1",
      api_key: undefined,
      force_streaming: false,
    }),
  );
});

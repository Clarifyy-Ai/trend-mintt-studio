"""Local settings. Secrets (KEY_NAMES and MCP_* connector secrets) live in the OS credential vault
(Windows Credential Manager via tmi.vault); .env keeps only non-secret settings. Values still found in
.env are moved into the vault on start (any non-test run; TMI_VAULT_IMPORT=0 opts out)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from tmi.paths import data_dir, project_root

KEY_NAMES = (
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "XAI_API_KEY",
    "OPENROUTER_API_KEY",
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_VOICE_ID",
    "IMAGE_API_KEY",
    "VIDEO_API_KEY",
    "TAVILY_API_KEY",
    "SERPER_API_KEY",
    "KLING_API_KEY",
    "KLING_ACCESS_KEY",
    "KLING_SECRET_KEY",
    "RUNWAY_API_KEY",
    "YOUTUBE_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET",
    "YOUTUBE_REFRESH_TOKEN",
    "YOUTUBE_ACCESS_TOKEN",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "SUPABASE_KEY",
    "REST_API_KEY",
)

MODEL_ENV_NAMES = {
    "openai_chat": "TMI_OPENAI_MODEL",
    "openai_image": "TMI_OPENAI_IMAGE_MODEL",
    "gemini_chat": "TMI_GEMINI_MODEL",
    "eleven_tts": "TMI_ELEVEN_MODEL",
}
MODEL_DEFAULTS = {
    "openai_chat": "gpt-6.2-astra",
    "openai_image": "gpt-image-2.5-flare",
    "gemini_chat": "gemini-3.8-flash",
    "eleven_tts": "eleven_v4",
}

PROVIDER_KEY_NAMES = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "xai": "XAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "serper": "SERPER_API_KEY",
    "kling": "KLING_API_KEY",
    "runway": "RUNWAY_API_KEY",
    "youtube": "YOUTUBE_ACCESS_TOKEN",
}
YOUTUBE_CREDENTIAL_NAMES = (
    "YOUTUBE_ACCESS_TOKEN", "YOUTUBE_REFRESH_TOKEN",
    "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET",
)


CONNECTOR_SECRET_PREFIX = "MCP_"


def is_secret_name(name: str) -> bool:
    """Provider keys and MCP connector secrets are vault-only."""
    return name in KEY_NAMES or str(name).startswith(CONNECTOR_SECRET_PREFIX)


def settings_env_path(root: Path) -> Path:
    """A stable local .env may be selected by the desktop launcher."""
    override = os.environ.get("TMI_ENV_FILE")
    return Path(override).expanduser().resolve() if override else root / ".env"

# Local safety caps used when a vendor page did not give a simple per-call USD
# price on 2026-11-20. They are not invoices. The owner sees them before granting.
DEFAULT_ESTIMATES = {
    "openai_chat": None,  # computed from the published token rates
    "gemini_chat": 0.05,
    "anthropic_chat": 0.05,   # per Auto-chat model turn via tmi.llm (no sourced price table yet)
    "xai_chat": 0.05,
    "openrouter_chat": 0.05,
    "gemini_image": 0.08,
    "gemini_video": 0.80,
    "eleven_tts": 0.15,
    "eleven_music": 0.30,
    "eleven_sfx": 0.08,
    "tavily": 0.01,
    "serper": 0.01,
    "wikimedia": 0.0,
    "kling": 0.80,
    "runway": 0.80,
    "youtube": 0.0,
}


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def write_env_file(path: Path, values: dict[str, str]) -> None:
    for key, value in values.items():
        if not key or "=" in key or "\n" in key or "\r" in key or "\n" in value or "\r" in value:
            raise ValueError("Settings keys and values must each fit on one line")
    existing: dict[str, str] = {}
    if path.is_file():
        existing = parse_env_text(path.read_text(encoding="utf-8"))
    existing.update(values)
    lines = [
        "# Trend Mintt Studio local secrets. Do not commit this file.",
        "# Created by configure or the Settings page.",
    ]
    for key in list(dict.fromkeys([*KEY_NAMES, *existing.keys()])):
        if key in existing:
            lines.append(f"{key}={existing[key]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


@dataclass
class Settings:
    project_root: Path
    data_dir: Path
    provider_mode: str = "mock"
    budget_usd: float = 10.0
    budget_inr: float = 5000.0
    inr_per_usd: float = 84.0
    allow_live_run: bool = False
    keys: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=lambda: dict(MODEL_DEFAULTS))
    estimates: dict[str, float | None] = field(default_factory=lambda: dict(DEFAULT_ESTIMATES))
    env_file: Path | None = None
    disabled_providers: set[str] = field(default_factory=set)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_allow_remote: bool = False
    ollama_fallback: bool = True  # use local Ollama when no cloud key or the cloud call fails
    chat_provider: str = "openai"  # openai | gemini; the model the desktop agent calls
    supabase_url: str = ""
    supabase_mode: str = "off"  # off | sync | primary
    connector_secrets: dict[str, str] = field(default_factory=dict)  # MCP_* values (vault; .env only as fallback)
    vault: object = field(default=None, repr=False, compare=False)  # tmi.vault.Vault holding KEY_NAMES + MCP_*

    def key(self, name: str) -> str:
        if name in YOUTUBE_CREDENTIAL_NAMES and "youtube" in self.disabled_providers:
            return ""
        for provider, key_name in PROVIDER_KEY_NAMES.items():
            if name == key_name and provider in self.disabled_providers:
                return ""
        return self.keys.get(name, "")

    def key_set(self, name: str) -> bool:
        return bool(self.key(name))

    def secret_values(self) -> list[str]:
        return [value for value in [*self.keys.values(), *self.connector_secrets.values()] if value]

    def public_view(self) -> dict:
        return {
            "provider_mode": self.provider_mode,
            "budget_usd": self.budget_usd,
            "budget_inr": self.budget_inr,
            "allow_live_run": self.allow_live_run,
            "data_dir": str(self.data_dir),
            "keys_present": {name: self.key_set(name) for name in KEY_NAMES},
            "models": dict(self.models),
            "disabled_providers": sorted(self.disabled_providers),
            "ollama_url": self.ollama_url,
            "ollama_model": self.ollama_model,
            "ollama_fallback": self.ollama_fallback,
            "chat_provider": self.chat_provider,
            "supabase_url": self.supabase_url,
            "supabase_mode": self.supabase_mode,
        }


def load_settings(
    root: Path | None = None,
    *,
    env_file: Path | None = None,
    environ: dict[str, str] | None = None,
    use_process_env: bool = True,
    data_path: Path | None = None,
    vault=None,
) -> Settings:
    root = (root or project_root()).resolve()
    file_values: dict[str, str] = {}
    env_path = env_file if env_file is not None else (settings_env_path(root) if use_process_env else root / ".env")
    if vault is None:
        from tmi.vault import default_vault

        vault = default_vault(Path(env_path))
    if _auto_import_enabled() and getattr(vault, "external", False):
        try:
            import_env_to_vault(Path(env_path), vault)
        except OSError:
            pass  # keep running on the .env values; the next start retries
    if env_path and Path(env_path).is_file():
        file_values = parse_env_text(Path(env_path).read_text(encoding="utf-8"))
    merged: dict[str, str] = dict(file_values)
    if getattr(vault, "external", False):
        try:
            connector_names = [n for n in vault.list_names() if n.startswith(CONNECTOR_SECRET_PREFIX)]
        except (OSError, NotImplementedError):
            connector_names = []
        for name in [*KEY_NAMES, *connector_names]:
            try:
                stored = vault.get(name)
            except OSError:
                stored = None
            if stored:
                merged[name] = stored
    if use_process_env:
        for key, value in os.environ.items():
            if key.startswith("TMI_") or key.startswith("MCP_") or key in KEY_NAMES:
                merged[key] = value
    if environ:
        merged.update(environ)
    mode = merged.get("TMI_PROVIDER_MODE", "mock").strip().lower() or "mock"
    if mode not in ("mock", "live"):
        mode = "mock"
    try:
        inr_per_usd = float(merged.get("TMI_INR_PER_USD", "84") or "84")
    except ValueError:
        inr_per_usd = 84.0
    try:
        budget_inr = float(merged.get("TMI_BUDGET_INR", "5000") or "5000")
    except ValueError:
        budget_inr = 5000.0
    try:
        budget = float(merged.get("TMI_BUDGET_USD", "") or (budget_inr / inr_per_usd))
    except ValueError:
        budget = budget_inr / inr_per_usd
    allow = merged.get("TMI_ALLOW_LIVE_RUN", "").strip() in ("1", "true", "yes")
    keys = {name: merged.get(name, "") for name in KEY_NAMES}
    disabled_providers = {
        provider for provider in PROVIDER_KEY_NAMES
        if merged.get(f"TMI_PROVIDER_{provider.upper()}_ENABLED", "1").strip().lower() in ("0", "false", "no")
    }
    models = {
        name: merged.get(env_name, MODEL_DEFAULTS[name]).strip() or MODEL_DEFAULTS[name]
        for name, env_name in MODEL_ENV_NAMES.items()
    }
    estimates = dict(DEFAULT_ESTIMATES)
    for name in list(estimates):
        raw = merged.get(f"TMI_ESTIMATE_{name.upper()}_USD")
        if raw:
            try:
                estimates[name] = float(raw)
            except ValueError:
                pass
    chosen_data = data_path or (
        Path(merged["TMI_DATA_DIR"]).expanduser()
        if merged.get("TMI_DATA_DIR")
        else data_dir(root)
    )
    if not chosen_data.is_absolute():
        chosen_data = (root / chosen_data).resolve()
    return Settings(
        ollama_url=(merged.get("TMI_OLLAMA_URL", "") or "http://127.0.0.1:11434").strip(),
        ollama_model=(merged.get("TMI_OLLAMA_MODEL", "") or "qwen2.5:7b").strip(),
        ollama_allow_remote=merged.get("TMI_OLLAMA_ALLOW_REMOTE", "").strip().lower() in ("1", "true", "yes"),
        ollama_fallback=merged.get("TMI_OLLAMA_FALLBACK", "1").strip().lower() not in ("0", "false", "no", "off"),
        chat_provider=_chat_provider(merged, keys),
        supabase_url=(merged.get("TMI_SUPABASE_URL") or "").strip(),
        supabase_mode=_supabase_mode(merged.get("TMI_SUPABASE_MODE")),
        project_root=root,
        data_dir=chosen_data,
        provider_mode=mode,
        budget_usd=budget,
        budget_inr=budget_inr,
        inr_per_usd=inr_per_usd,
        allow_live_run=allow,
        keys=keys,
        models=models,
        estimates=estimates,
        env_file=Path(env_path).resolve(),
        disabled_providers=disabled_providers,
        connector_secrets={k: v for k, v in merged.items() if k.startswith("MCP_") and v},
        vault=vault,
    )


def _supabase_mode(value: str | None) -> str:
    mode = (value or "off").strip().lower()
    return mode if mode in ("off", "sync", "primary") else "off"


def _chat_provider(merged: dict[str, str], keys: dict[str, str]) -> str:
    chosen = (merged.get("TMI_CHAT_PROVIDER") or "").strip().lower()
    if chosen in ("openai", "gemini"):
        return chosen
    if keys.get("GEMINI_API_KEY") and not keys.get("OPENAI_API_KEY"):
        return "gemini"
    return "openai"


def _auto_import_enabled() -> bool:
    """Move .env secrets into the vault automatically (SECURITY_AUDIT S3: source runs too).

    Off under pytest (hermetic tests) and when TMI_VAULT_IMPORT=0."""
    import sys

    if "pytest" in sys.modules:
        return False
    return os.environ.get("TMI_VAULT_IMPORT", "1").strip().lower() not in ("0", "false", "no", "off")


def _strip_env_secrets(env_path: Path, names) -> None:
    if not env_path.is_file():
        return
    values = parse_env_text(env_path.read_text(encoding="utf-8"))
    if not any(name in values for name in names):
        return
    for name in names:
        values.pop(name, None)
    lines = [
        "# Trend Mintt Studio local settings. API keys live in the OS credential vault.",
        "# Created by configure or the Settings page.",
    ]
    lines += [f"{key}={value}" for key, value in values.items()]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass


def import_env_to_vault(env_path: Path, vault) -> list[str]:
    """Move secret values (KEY_NAMES and MCP_* connector secrets) from .env into the vault and drop them.
    Non-secret settings stay in .env. Returns the moved names (never values)."""
    env_path = Path(env_path)
    if not getattr(vault, "external", False) or not env_path.is_file():
        return []
    values = parse_env_text(env_path.read_text(encoding="utf-8"))
    present = [name for name in values if is_secret_name(name)]
    moved = []
    for name in present:
        if values[name]:
            vault.set(name, values[name])
            moved.append(name)
    _strip_env_secrets(env_path, present)
    return moved


def save_settings_values(env_path: Path, values: dict[str, str], vault=None) -> None:
    """Write settings: secret KEY_NAMES go to the vault, everything else to .env."""
    env_path = Path(env_path)
    if vault is None:
        from tmi.vault import default_vault

        vault = default_vault(env_path)
    if not getattr(vault, "external", False):
        write_env_file(env_path, values)
        return
    for key, value in values.items():
        if not key or "=" in key or "\n" in key or "\r" in key or "\n" in value or "\r" in value:
            raise ValueError("Settings keys and values must each fit on one line")
    secrets = {k: v for k, v in values.items() if is_secret_name(k)}
    plain = {k: v for k, v in values.items() if not is_secret_name(k)}
    for name, value in secrets.items():
        if value:
            vault.set(name, value)
        else:
            vault.delete(name)
    if plain or not env_path.exists():
        write_env_file(env_path, plain)
    on_disk = parse_env_text(env_path.read_text(encoding="utf-8")) if env_path.is_file() else {}
    _strip_env_secrets(env_path, [*KEY_NAMES, *(k for k in on_disk if is_secret_name(k))])


def save_secret_value(settings: Settings, name: str, value: str) -> None:
    """Store one setting for this Settings object; secrets go to its vault, not .env."""
    path = Path(settings.env_file or settings_env_path(settings.project_root))
    save_settings_values(path, {name: value}, settings.vault)
    if name in KEY_NAMES:
        settings.keys[name] = value
    elif name.startswith(CONNECTOR_SECRET_PREFIX):
        if value:
            settings.connector_secrets[name] = value
        else:
            settings.connector_secrets.pop(name, None)

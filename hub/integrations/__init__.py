"""Integraciones con servicios externos (GitHub, Ollama, LLM genérico)."""
from hub.integrations.github_client import GitHubClient
from hub.integrations.local_llm_client import LocalLLMClient, LocalLLMError
from hub.integrations.ollama_client import OllamaCloudClient
from hub.integrations.openai_compat_client import OpenAICompatClient


def create_llm_client(provider: str, api_url: str = "", model: str = "",
                      api_key: str = "", servers=None):
    """Factory: retorna el client correcto según provider.

    Returns OllamaCloudClient, OpenAICompatClient, LocalLLMClient, o None si
    no hay api_key para los proveedores de un solo endpoint.
    """
    if provider == "qwen_local":
        if not servers:
            raise ValueError(
                "[llm] provider = \"qwen_local\" requiere [[llm.servers]]")
        return LocalLLMClient(servers)

    if not api_key:
        return None

    if provider == "ollama":
        return OllamaCloudClient(api_url=api_url, model=model, api_key=api_key)

    return OpenAICompatClient(api_url=api_url, model=model, api_key=api_key)


def resolve_llm_api_key(config) -> str:
    """Resuelve la API key del proveedor de endpoint único."""
    from hub.secrets import env_secret, resolve_secret
    api_key = getattr(config, "llm_api_key", "")
    if api_key:
        key = resolve_secret(api_key)
        if key:
            return key
    if key := env_secret("LLM_API_KEY"):
        return key
    provider_env = {
        "openrouter": "OPENROUTER_API_KEY",
        "openai": "OPENAI_API_KEY",
        "together": "TOGETHER_API_KEY",
        "groq": "GROQ_API_KEY",
        "ollama": "OLLAMA_API_KEY",
    }
    env_name = provider_env.get(getattr(config, "llm_provider", ""), "")
    if env_name:
        return env_secret(env_name)
    return ""


def build_llm_client(config):
    """Construye el cliente LLM desde la config completa (dashboard y CLI)."""
    provider = getattr(config, "llm_provider", "ollama")
    if provider == "qwen_local":
        servers = getattr(config, "llm_servers", None) or []
        return create_llm_client(provider, servers=servers)
    return create_llm_client(
        provider,
        api_url=getattr(config, "llm_api_url", ""),
        model=getattr(config, "llm_model", ""),
        api_key=resolve_llm_api_key(config),
    )


__all__ = ["GitHubClient", "OllamaCloudClient", "OpenAICompatClient",
           "LocalLLMClient", "LocalLLMError", "create_llm_client",
           "resolve_llm_api_key", "build_llm_client"]

import pytest
from pydantic import SecretStr

from ragforge.core.config import get_settings
from ragforge.providers import MissingProviderKey, embeddings, llm


@pytest.mark.parametrize(
    ("preference", "supplied", "chosen"),
    [
        ("fake", ("openai",), "openai"),
        ("openai", ("anthropic",), "anthropic"),
        ("anthropic", ("openai",), "openai"),
        ("anthropic", ("openai", "anthropic"), "anthropic"),
        ("fake", ("openai", "anthropic"), "openai"),
    ],
)
def test_hosted_answer_uses_tenant_key(
    monkeypatch: pytest.MonkeyPatch, preference: str, supplied: tuple[str, ...], chosen: str
) -> None:
    monkeypatch.setattr(get_settings(), "llm_provider", preference)
    for tenant in ("first", "second"):
        keys = {vendor: SecretStr(f"unit-test-{tenant}-{vendor}") for vendor in supplied}
        adapter = llm.get_llm(keys)
        assert isinstance(adapter, llm.AnthropicLLM if chosen == "anthropic" else llm.OpenAILLM)
        try:
            assert adapter.client.api_key == keys[chosen].get_secret_value()
        finally:
            adapter.client.close()


def test_local_embeddings_survive_openai_key_for_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "embedding_provider", "local")
    local = embeddings.FakeEmbedder()
    monkeypatch.setattr(embeddings, "_local_embedder", lambda model: local)
    assert embeddings.get_embedder({"openai": SecretStr("unit-test")}) is local


def test_tenant_can_use_openai_embeddings_in_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "embedding_provider", "fake")
    for tenant in ("first", "second"):
        key = SecretStr(f"unit-test-{tenant}")
        adapter = embeddings.get_embedder({"openai": key})
        assert isinstance(adapter, embeddings.OpenAIEmbedder)
        try:
            assert adapter.client.api_key == key.get_secret_value()
        finally:
            adapter.client.close()
    assert isinstance(embeddings.get_embedder({}), embeddings.FakeEmbedder)


def test_no_tenant_credentials_cannot_use_operator_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    for vendor in ("openai", "anthropic"):
        monkeypatch.setenv(f"{vendor.upper()}_API_KEY", "unit-test-operator")
        monkeypatch.setattr(settings, f"{vendor}_api_key", SecretStr("unit-test-operator"))
        monkeypatch.setattr(settings, "llm_provider", vendor)
        with pytest.raises(MissingProviderKey):
            llm.get_llm({})
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    with pytest.raises(MissingProviderKey):
        embeddings.get_embedder({"anthropic": SecretStr("unit-test-anthropic")})
    monkeypatch.setattr(settings, "llm_provider", "fake")
    assert isinstance(llm.get_llm({}), llm.FakeLLM)

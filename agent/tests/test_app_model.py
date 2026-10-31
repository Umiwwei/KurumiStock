import httpx
import pytest
from openai import AsyncOpenAI

from app.model import ModelError, OpenAICompatibleModel


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_model_error_keeps_status_code_but_not_the_key():
    transport = httpx.MockTransport(lambda r: httpx.Response(429, json={"error": {"message": "slow down"}}))
    model = OpenAICompatibleModel("http://model.test", "sk-test-secret", "m")
    model._client = AsyncOpenAI(base_url="http://model.test", api_key="sk-test-secret", max_retries=0,
                                http_client=httpx.AsyncClient(transport=transport))
    with pytest.raises(ModelError) as e:
        async for _ in model.stream([{"role": "user", "content": "hi"}], None, 10):
            pass
    assert "status=429" in str(e.value) and "sk-test-secret" not in str(e.value)
    assert e.value.transient


@pytest.mark.anyio
async def test_client_errors_are_not_transient():
    transport = httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {"message": "bad"}}))
    model = OpenAICompatibleModel("http://model.test", "k", "m")
    model._client = AsyncOpenAI(base_url="http://model.test", api_key="k", max_retries=0,
                                http_client=httpx.AsyncClient(transport=transport))
    with pytest.raises(ModelError) as e:
        async for _ in model.stream([{"role": "user", "content": "hi"}], None, 10):
            pass
    assert not e.value.transient

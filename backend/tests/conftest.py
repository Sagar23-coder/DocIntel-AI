# Tests must never consume a real user's cloud allowance, even if .env exists.
import pytest
@pytest.fixture(autouse=True)
def no_live_cloud(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY','')
    monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','false')
    monkeypatch.delenv('DOCINTEL_GROQ_USAGE_DB',raising=False)

    monkeypatch.setenv('DOCINTEL_DEPLOYMENT','local')
    monkeypatch.setenv('DOCINTEL_ACCESS_PASSWORD','')
    monkeypatch.setenv('DOCINTEL_ALLOWED_HOSTS','')

    from app import security
    security.BUCKETS.clear()
    monkeypatch.setattr(security,"LOCAL_HOSTS",security.LOCAL_HOSTS|{"testclient"})

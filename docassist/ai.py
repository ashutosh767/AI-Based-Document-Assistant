"""Chooses the AI service, model and key for each account."""
from __future__ import annotations

import hashlib
from collections import OrderedDict

import openai
from openai import AsyncOpenAI
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .db import AiChoice, ApiKey
from .llm import LLM, PROVIDERS, Provider
from .vault import lock, unlock


class BadKey(ValueError):
    """The key was not accepted; the message is safe to show the user."""


def server_key(provider: Provider) -> str:
    return {"openai": settings.openai_api_key, "gemini": settings.gemini_api_key}[provider.id]


def models_for(provider: Provider) -> list[str]:
    preferred = {"openai": settings.openai_model, "gemini": settings.gemini_model}[provider.id]
    return list(dict.fromkeys([preferred, *provider.models]))


class AI:
    def __init__(self) -> None:
        # Clients are reused so that each key keeps one connection pool and one call limit.
        self._cache: OrderedDict[tuple, LLM] = OrderedDict()

    def _key(self, db: Session, user_id: int, provider: Provider) -> tuple[str, bool]:
        """The person's own key if they saved one, otherwise the server's."""
        row = db.get(ApiKey, (user_id, provider.id))
        own = unlock(row.secret) if row else None
        return (own, True) if own else (server_key(provider), False)

    def for_user(self, db: Session, user_id: int) -> LLM:
        choice = db.get(AiChoice, user_id)
        if choice:
            provider = PROVIDERS[choice.provider]
        else:  # nobody has chosen: use whichever service this server has a key for
            provider = next((p for p in PROVIDERS.values() if server_key(p)), PROVIDERS["openai"])
        key, own = self._key(db, user_id, provider)
        models = models_for(provider)
        model = choice.model if choice and choice.model in models else models[0]
        cache_key = (provider.id, model, own, hashlib.sha256(key.encode()).hexdigest())
        llm = self._cache.get(cache_key)
        if llm is None:
            llm = self._cache[cache_key] = LLM(provider=provider, model=model, api_key=key)
            llm.own_key = own
            if len(self._cache) > 64:
                self._cache.popitem(last=False)
        self._cache.move_to_end(cache_key)
        return llm

    def describe(self, db: Session, user_id: int) -> dict:
        """For the Account page. Never includes a key, only its last four characters."""
        llm = self.for_user(db, user_id)
        saved = {k.provider: k.hint for k in db.scalars(select(ApiKey).where(ApiKey.user_id == user_id))}
        return {
            "provider": llm.provider.id, "label": llm.provider.label, "model": llm.model,
            "available": llm.available, "own_key": llm.own_key, "sends_ids": llm.provider.sends_ids,
            "options": [
                {"id": p.id, "label": p.label, "models": models_for(p), "key_hint": saved.get(p.id),
                 "server_key": bool(server_key(p))}
                for p in PROVIDERS.values()
            ],
        }  # fmt: skip

    async def check_key(self, provider: Provider, key: str) -> None:
        """Ask the service to list its models, which is free and proves the key works."""
        client = AsyncOpenAI(api_key=key, base_url=provider.base_url, timeout=20, max_retries=1)
        try:
            await client.models.list()
        except openai.APIConnectionError as exc:
            raise BadKey(f"Could not reach {provider.label} to check the key. Try again.") from exc
        except openai.RateLimitError:
            pass  # recognised, just busy or out of quota
        except openai.PermissionDeniedError as exc:
            # Restricted OpenAI keys may not list models yet still work for everything else.
            if provider.id != "openai":
                raise BadKey(f"{provider.label} did not accept that key.") from exc
        except openai.APIStatusError as exc:
            if exc.status_code >= 500:
                raise BadKey(f"{provider.label} is having problems. Try again shortly.") from exc
            raise BadKey(f"{provider.label} did not accept that key. Copy it again and check nothing is missing.") from exc
        finally:
            await client.close()

    def save(self, db: Session, user_id: int, provider: Provider, model: str | None, key: str | None) -> None:
        choice = db.get(AiChoice, user_id) or AiChoice(user_id=user_id)
        choice.provider, choice.model = provider.id, model or models_for(provider)[0]
        db.add(choice)
        if key:
            row = db.get(ApiKey, (user_id, provider.id)) or ApiKey(user_id=user_id, provider=provider.id)
            row.secret, row.hint = lock(key), key[-4:]
            db.add(row)

    def forget_key(self, db: Session, user_id: int, provider: Provider) -> None:
        db.execute(delete(ApiKey).where(ApiKey.user_id == user_id, ApiKey.provider == provider.id))

    async def close(self) -> None:
        for llm in self._cache.values():
            await llm.close()
        self._cache.clear()

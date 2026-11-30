"""Free-tier LLM access: Google Gemini first, Groq as fallback. Both return strict JSON."""

import json
import logging
import time

import httpx

import config

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, client: httpx.Client):
        self.client = client
        self._last_call = 0.0
        self.gemini_exhausted = False

    def available(self) -> bool:
        return bool(config.GEMINI_API_KEY or config.GROQ_API_KEY)

    def _throttle(self) -> None:
        wait = config.LLM_MIN_INTERVAL_SEC - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def json(self, system: str, prompt: str) -> dict:
        self._throttle()
        if config.GEMINI_API_KEY and not self.gemini_exhausted:
            try:
                return self._gemini(system, prompt)
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    log.warning("Gemini free quota hit (429)%s", "; switching to Groq" if config.GROQ_API_KEY else "")
                    self.gemini_exhausted = True
                elif not config.GROQ_API_KEY:
                    raise LLMError(f"Gemini error {e.response.status_code}: {e.response.text[:300]}") from e
            except (json.JSONDecodeError, KeyError, IndexError) as e:
                if not config.GROQ_API_KEY:
                    raise LLMError(f"Bad Gemini response: {e}") from e
        if config.GROQ_API_KEY:
            try:
                return self._groq(system, prompt)
            except httpx.HTTPStatusError as e:
                raise LLMError(f"Groq error {e.response.status_code}: {e.response.text[:300]}") from e
            except (json.JSONDecodeError, KeyError, IndexError) as e:
                raise LLMError(f"Bad Groq response: {e}") from e
        if self.gemini_exhausted:
            raise LLMError(
                "Gemini free daily quota is used up. Add a free GROQ_API_KEY secret as a backup, "
                "or lower LLM_MAX_JOBS_PER_RUN. Scoring resumes automatically when the quota resets."
            )
        raise LLMError("No LLM available (set GEMINI_API_KEY or GROQ_API_KEY)")

    def _gemini(self, system: str, prompt: str) -> dict:
        r = self.client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent",
            headers={"x-goog-api-key": config.GEMINI_API_KEY},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
            },
            timeout=90,
        )
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)

    def _groq(self, system: str, prompt: str) -> dict:
        r = self.client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
            json={
                "model": config.GROQ_MODEL,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
                "temperature": 0.2,
            },
            timeout=90,
        )
        r.raise_for_status()
        return json.loads(r.json()["choices"][0]["message"]["content"])

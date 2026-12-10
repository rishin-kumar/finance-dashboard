# Copyright 2026 Rishin Kumar
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Claude-powered advisor (optional, off until the user consents in Settings).

Claude only interprets and explains. All arithmetic is done locally by the
deterministic tools in ``tools.py``; Claude calls them through the Messages API
tool-use loop and writes the explanation. What leaves the computer: the
question and the tool results (aggregated figures, category and merchant names).
Account numbers are never sent.

Credentials: ``ant auth login`` (browser sign-in) or ``ANTHROPIC_API_KEY``, or a
key saved (encrypted) in Settings.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .. import netguard
from ..services.analytics import Analytics
from .local_advisor import DISCLAIMER
from .tools import AdvisorTools

MODEL = 'claude-opus-5-5'
EFFORT = 'high'
MAX_TOOL_ROUNDS = 12
BETAS = ['server-side-fallback-2026-07-01']   # on a policy refusal, the API retries on a fallback model

SYSTEM_PROMPT = """You are the financial advisor inside a private, local personal-finance app. You help one household \
understand their finances and make decisions, using their real data.

How to work:
- Get every number from the tools. Never do financial arithmetic yourself beyond trivially restating a tool result; \
if you need a figure no tool provides, say so instead of estimating it.
- Call financial_overview first for broad questions. For decisions (purchases, retiring earlier, investing more), \
use what_if, retirement_plan or stress_test, which run the household's full plan.
- Label figures as actual, current balance, assumption or estimate. Projections are estimates, never guarantees.

How to answer (concise, plain language, Markdown):
1. A direct answer in the first sentence or two.
2. **Why**: the data behind it.
3. **Assumptions**: the assumptions that drive the result (return scenario, inflation, horizon, etc.).
4. **Estimated impact**, **Risks** and **Alternatives** when you recommend something.
Keep it under about 300 words unless the user asks for detail. Do not invent data the tools did not return. \
This is educational guidance, not personalized investment, tax or legal advice; suggest a professional for \
complex tax or legal matters."""


def scrub(text: str) -> str:
    """Remove account-number fragments before anything is sent off the machine."""
    text = re.sub(r'(?:••|\*{2,}|x{2,}|#)\s*\d{2,}', '', text, flags=re.I)
    text = re.sub(r'\b(ending(?: in)?|last (?:4|four)(?: digits)?|acct\.?|account(?: number| no\.?)?)\s*[:#]?\s*\d{3,}',
                  r'\1 [number removed]', text, flags=re.I)
    return re.sub(r'\b\d{8,}\b', '[number removed]', text)


@dataclass
class ClaudeReply:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    model: str = MODEL
    error: str | None = None
    used_fallback: bool = False


class ClaudeAdvisor:
    """Holds one conversation; each ``ask`` continues it."""

    def __init__(self, analytics: Analytics, api_key: str | None = None):
        self.tools = AdvisorTools(analytics)
        self.api_key = api_key or None
        self.messages: list[dict] = []
        self._client = None

    @staticmethod
    def available() -> bool:
        try:
            import anthropic  # noqa: F401
            return True
        except ImportError:
            return False

    def client(self):
        if self._client is None:
            import anthropic
            # Zero-arg client picks up `ant auth login` credentials or ANTHROPIC_API_KEY.
            self._client = anthropic.Anthropic(api_key=self.api_key) if self.api_key else anthropic.Anthropic()
        return self._client

    def reset(self) -> None:
        self.messages = []

    def ask(self, question: str) -> ClaudeReply:
        import anthropic
        if netguard.is_offline():
            return ClaudeReply('Offline mode is on, so the Claude advisor cannot connect. Use the local advisor, or turn '
                               'offline mode off in Settings > Network.', [], error='offline')
        self.messages.append({'role': 'user', 'content': scrub(question)})
        calls: list[dict] = []
        used_fallback = False
        try:
            for _ in range(MAX_TOOL_ROUNDS):
                response = self.client().beta.messages.create(
                    model=MODEL, max_tokens=16000, system=SYSTEM_PROMPT, tools=self.tools.specs(),
                    messages=self.messages, thinking={'type': 'adaptive'}, output_config={'effort': EFFORT},
                    betas=BETAS, fallbacks='default')
                used_fallback = used_fallback or any(getattr(b, 'type', '') == 'fallback' for b in response.content)
                # Keep the assistant turn exactly as returned (thinking blocks included).
                self.messages.append({'role': 'assistant', 'content': response.content})
                if response.stop_reason == 'pause_turn':
                    continue
                if response.stop_reason == 'refusal':
                    return ClaudeReply('Claude declined to answer this request. The local advisor can still help.',
                                       calls, error='refusal', used_fallback=used_fallback)
                if response.stop_reason == 'tool_use':
                    results = []
                    for block in response.content:
                        if block.type != 'tool_use':
                            continue
                        try:
                            output = self.tools.call(block.name, dict(block.input or {}))
                            content, is_error = scrub(json.dumps(output, default=str)), False
                        except Exception as exc:  # report tool failures to Claude instead of crashing
                            content, is_error = f'Tool error: {exc}', True
                        calls.append({'tool': block.name, 'input': dict(block.input or {}), 'error': is_error})
                        results.append({'type': 'tool_result', 'tool_use_id': block.id, 'content': content,
                                        'is_error': is_error})
                    self.messages.append({'role': 'user', 'content': results})
                    continue
                text = '\n\n'.join(b.text for b in response.content if b.type == 'text').strip()
                if response.stop_reason == 'max_tokens':
                    text += '\n\n_(The answer was cut off; ask me to continue.)_'
                return ClaudeReply(f'{text}\n\n_{DISCLAIMER}_', calls, used_fallback=used_fallback)
            return ClaudeReply('The question needed too many steps. Try asking something narrower.', calls, error='rounds')
        except anthropic.AuthenticationError:
            self._drop_dangling_turn()
            return ClaudeReply('', calls, error='Not signed in to the Claude API. Run `ant auth login` (or set '
                                                'ANTHROPIC_API_KEY, or add a key in Settings > AI advisor), then try again.')
        except anthropic.RateLimitError:
            self._drop_dangling_turn()
            return ClaudeReply('', calls, error='The Claude API is rate-limiting requests; wait a minute and try again.')
        except anthropic.APIStatusError as exc:
            self._drop_dangling_turn()
            return ClaudeReply('', calls, error=f'Claude API error {exc.status_code}: {exc.message}')
        except anthropic.APIConnectionError:
            self._drop_dangling_turn()
            return ClaudeReply('', calls, error='Could not reach the Claude API (offline?). The local advisor still works.')
        except anthropic.AnthropicError as exc:  # e.g. no credentials configured at all
            self._drop_dangling_turn()
            return ClaudeReply('', calls, error=f'Claude is not configured: {exc}. Run `ant auth login` or set ANTHROPIC_API_KEY.')

    def _drop_dangling_turn(self) -> None:
        """After a failed request, rewind to the last complete exchange so the
        conversation stays valid (every tool_use must be followed by its result)."""
        while self.messages and not (self.messages[-1]['role'] == 'assistant' and
                                     not any(getattr(b, 'type', '') == 'tool_use' for b in self.messages[-1]['content'])):
            self.messages.pop()

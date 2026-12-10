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

"""Advisors: the local rule-based one, the tools, and the Claude loop (mocked)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from finance_app import netguard
from finance_app.advisor.claude_advisor import ClaudeAdvisor, scrub
from finance_app.advisor.local_advisor import LocalAdvisor
from finance_app.advisor.tools import AdvisorTools

SPEC_QUESTIONS = [  # verbatim from the SRS, section "AI financial assistant"
    'Am I spending more than I should?', 'Which expense category increased the most this month?',
    'How much did I spend on restaurants this year?', 'What is my current savings rate?',
    'How much am I saving annually?', 'Am I on track to retire at 60?', 'How much money will I need at retirement?',
    'What happens if I retire five years earlier?', 'What happens if the stock market drops 30%?',
    'How much should I invest monthly to reach a $3 million portfolio?', 'Can I afford a $50,000 vehicle?',
    'What is my current net worth?', 'How much of my portfolio is exposed to stocks?',
    'Am I financially prepared for an unexpected job loss?',
    # extra phrasings people use
    'Why did my dining expenses increase?', 'Should I pay off debt or invest?', 'Am I on track for my goals?',
]


@pytest.mark.parametrize('question', SPEC_QUESTIONS)
def test_local_advisor_answers_every_spec_question(demo, question):
    answer = LocalAdvisor(demo).ask(question)
    text = answer.markdown()
    assert len(text) > 120
    assert 'not a guarantee' in text.lower() or 'estimate' in text.lower()  # forecasts are never guaranteed
    assert answer.assumptions or answer.data  # states what it relied on


def test_tools_return_json_serializable_data(demo):
    tools = AdvisorTools(demo)
    names = [s['name'] for s in tools.specs()]
    assert len(names) == len(set(names))
    for name in names:
        args = {'what_if': {'kind': 'buy_car', 'params': {'price': 40000}},
                'savings_target': {'target': 3_000_000},
                'spending_by_category': {'start': '2026-01-01', 'end': '2026-12-10'}}.get(name, {})
        try:
            json.dumps(tools.call(name, args), default=str)
        except (KeyError, ValueError, TypeError) as exc:  # pragma: no cover - surfaces the tool name
            pytest.fail(f'{name}: {exc!r}')


def test_scrub_removes_account_numbers():
    assert '12345678' not in scrub('account 12345678 balance')
    assert '4321' not in scrub('card ending 4321') and '4321' not in scrub('account #4321')
    assert '$4,321' in scrub('I spent $4,321 on travel')


def _block(**kw):
    return SimpleNamespace(**kw)


class FakeMessages:
    def __init__(self):
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if len(self.requests) == 1:
            return SimpleNamespace(stop_reason='tool_use', content=[
                _block(type='thinking', thinking='', signature='sig'),
                _block(type='tool_use', id='tu1', name='financial_overview', input={})])
        return SimpleNamespace(stop_reason='end_turn', content=[_block(type='text', text='Your net worth is about $1.2M.')])


def test_claude_loop_runs_tools_and_keeps_assistant_turns(demo, monkeypatch):
    monkeypatch.setattr(netguard, 'is_offline', lambda: False)  # a fake client below: nothing is really sent
    advisor = ClaudeAdvisor(demo, api_key='test')
    fake = FakeMessages()
    advisor._client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    reply = advisor.ask('What is my net worth? My account is 9876543210.')
    assert reply.error is None and 'net worth' in reply.text
    assert [c['tool'] for c in reply.tool_calls] == ['financial_overview']
    first = fake.requests[0]
    assert first['model'] == 'claude-opus-5-5' and first['thinking'] == {'type': 'adaptive'}
    assert '9876543210' not in json.dumps(first['messages'], default=str)
    # The assistant turn with the thinking block is sent back unchanged, followed by the tool result.
    second = fake.requests[1]['messages']
    assert second[1]['content'][0].type == 'thinking'
    assert second[2]['content'][0]['type'] == 'tool_result'

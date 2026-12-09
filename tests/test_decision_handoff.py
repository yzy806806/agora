"""Verify the consumer's context, not just the existence of an edge."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from hermes_plugins.agora.agora import chat, execution, motion
from hermes_plugins.agora.agora.discussion import driver as d
from hermes_plugins.agora.agora.kanban_compat import kanban_db as kb


@pytest.fixture
def board():
    with closing(kb.connect()) as conn:
        root = chat.ensure_chat_root(conn, project_name="decision-demo", tenant="agora-decision-demo")
        mid = motion.create_motion(conn, chat_root_id=root, title="Choose a format", participants=["dev"], chair="chair", tenant="agora-decision-demo")
        yield conn, mid


def speak(conn, mid):
    motion.add_speech(conn, motion_id=mid, role="dev", round_num=1, stance="support", content="Use the format as specified.")


def specs():
    return [{"item": "Implement the parser", "owner": "dev"},
            {"item": "Verify the parser", "owner": "dev", "depends_on": [1], "acceptance_criteria": ["保留符号 {a:b}；空输入返回 []"]}]


def test_decision_and_acceptance_survive_prerequisite_and_replay(board):
    conn, mid = board
    speak(conn, mid)
    reason = "Preserve the exact input format (case 7315)"
    receipt = motion.close_motion(conn, motion_id=mid, decision="adopted", rationale=reason, action_items=specs(), dispatch=True)
    first, second = receipt['created_tasks']
    assert set(kb.parent_ids(conn, second)) == {mid, first}
    assert kb.complete_task(conn, first, result="Parser implemented")
    context = kb.build_worker_context(conn, second)
    for item in (reason, specs()[1]['acceptance_criteria'][0], "Parser implemented"):
        assert item in context
    assert specs()[1]['acceptance_criteria'][0] in kb.get_task(conn, second).body
    # No re-render, new cards or replacement of the first decision on a late close.
    replay = motion.close_motion(conn, motion_id=mid, decision="error", rationale="late", dispatch=True)
    assert replay['decision'] == 'adopted' and replay['created_tasks'] == [first, second]
    assert execution.motion_to_tasks(conn, motion_id=mid, title='retry', action_items=specs()) == [first, second]
    assert motion.get_motion(conn, mid)['action_items'] == ['Implement the parser', 'Verify the parser']
    assert motion.get_motion(conn, mid)['action_specs'][1] == specs()[1]


def test_partial_close_rolls_back_and_can_retry(board, monkeypatch):
    conn, mid = board
    speak(conn, mid)
    real_create = kb.create_task
    def fail_second(c, **kw):
        if kw['title'] == specs()[1]['item']:
            raise RuntimeError('fixture interruption')
        return real_create(c, **kw)
    with monkeypatch.context() as m:
        m.setattr(kb, 'create_task', fail_second)
        with pytest.raises(RuntimeError, match='fixture interruption'):
            motion.close_motion(conn, motion_id=mid, decision='adopted', action_items=specs(), dispatch=True)
    assert kb.get_task(conn, mid).status != 'done'
    assert not kb.child_ids(conn, mid)
    assert len(motion.close_motion(conn, motion_id=mid, decision='adopted', action_items=specs(), dispatch=True)['created_tasks']) == 2


def test_concurrent_close_returns_same_cards(board):
    conn, mid = board
    speak(conn, mid)
    barrier = Barrier(2)
    def finalize(_):
        with closing(kb.connect()) as other:
            barrier.wait(timeout=10)
            return motion.close_motion(other, motion_id=mid, decision='adopted', rationale='first wins', action_items=specs(), dispatch=True)['created_tasks']
    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = list(pool.map(finalize, (1, 2)))
    assert len(one) == 2 and one == two and set(kb.child_ids(conn, mid)) == set(one)


@pytest.mark.parametrize('deps', [[0], [2], [True], '1'])
def test_invalid_dependency_does_not_partially_dispatch(board, deps):
    conn, mid = board
    speak(conn, mid)
    items = specs()
    items[1]['depends_on'] = deps
    with pytest.raises(ValueError):
        motion.close_motion(conn, motion_id=mid, decision='adopted', action_items=items, dispatch=True)
    assert not kb.child_ids(conn, mid) and kb.get_task(conn, mid).status != 'done'


def test_failed_speaker_is_not_participation(board, monkeypatch):
    conn, mid = board
    driver = d.DiscussionDriver(mid, 'chair', ['dev'])
    monkeypatch.setattr(d, 'spawn_chair_speak', lambda *a, **kw: {'reply':'{"opening":"topic","next_speaker":"dev"}', 'error':None})
    monkeypatch.setattr(d, 'spawn_agent_speak', lambda **kw: {'reply':'', 'error':'Worker profile not found', 'error_kind':'missing_profile'})
    result = driver.run()
    assert result.decision == 'error' and 'profile not found' in motion.get_motion(conn, mid)['rationale']
    assert not motion.get_speeches(conn, mid) and not motion.get_votes(conn, mid) and not kb.child_ids(conn, mid)


def test_invalid_ballot_not_an_abstention(board, monkeypatch):
    conn, mid = board
    driver = d.DiscussionDriver(mid, 'chair', ['dev'])
    monkeypatch.setattr(driver, '_spawn_with_retry', lambda *a: {'reply':'not a ballot', 'error':None})
    with pytest.raises(d.TurnFailed):
        driver._cast_vote('dev', 'vote')
    assert motion.get_votes(conn, mid) == []
    monkeypatch.setattr(driver, '_spawn_with_retry', lambda *a: {'reply':'{"vote":"abstain"}', 'error':None})
    driver._cast_vote('dev', 'vote')
    assert [v['value'] for v in motion.get_votes(conn, mid)] == ['abstain']


def test_finalize_reads_late_terms_and_only_commits_valid_summary(board, monkeypatch):
    conn, mid = board
    for i in range(7):
        motion.add_speech(conn, motion_id=mid, role='dev', round_num=i+1, stance='neutral', content='a'*4600)
    marker = 'Final ruling: preserve case and braces {a:b}'
    motion.add_speech(conn, motion_id=mid, role='dev', round_num=8, stance='support', content='z'*6900+marker)
    def chair(_name, prompt, **kw):
        assert marker in prompt
        return {'reply':'{"decision":"adopted","summary":"Keep case","action_items":[{"item":"Verify","acceptance_criteria":["{a:b}"]}]}','error':None}
    monkeypatch.setattr(d, 'spawn_chair_speak', chair)
    result = d.DiscussionDriver(mid,'chair',['dev'])._finalize('format', motion.get_motion(conn, mid))
    assert result.decision == 'adopted' and result.created_tasks
    assert '{a:b}' in kb.get_task(conn,result.created_tasks[0]).body

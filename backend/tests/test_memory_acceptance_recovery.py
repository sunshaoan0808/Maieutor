from copy import deepcopy
from scripts import resume_memory_acceptance as recovery
from scripts.evaluate_memory_acceptance import key


def triple(*, error_arm=None, correct=True, latency=1000):
    return [{"model":"deepseek-v4.1-flash","case_id":"recent:0","repetition":0,"arm":arm,
             "ok":arm!=error_arm,"correct":correct,"end_to_end_ttft_ms":latency if arm!=error_arm else None}
            for arm in ("A","B","C")]


def test_only_complete_same_identity_transport_triplets_are_selectable():
    rows=triple()
    assert recovery.complete_triplet(rows)
    assert not recovery.complete_triplet(rows[:2])
    assert not recovery.complete_triplet(triple(error_arm="B"))
    rows[1]["repetition"]=1
    assert not recovery.complete_triplet(rows)


def test_retry_replaces_entire_group_not_just_the_failed_or_slowest_row():
    old=triple(error_arm="B",latency=10)
    selected={key(row):row for row in old}
    retry=triple(correct=False,latency=5000)
    assert recovery.install_triplet(selected,retry)
    assert list(selected.values())==retry
    assert all(row["correct"] is False and row["end_to_end_ttft_ms"]==5000 for row in selected.values())


def test_partial_retry_never_mixes_with_successful_rows_of_an_old_attempt():
    selected={key(row):row for row in triple(error_arm="C")}
    before=deepcopy(selected)
    assert not recovery.install_triplet(selected,triple(error_arm="A"))
    assert selected==before


def test_schema_error_is_a_scored_failure_and_not_a_transport_retry():
    rows=triple()
    rows[1].update(ok=False,transport_ok=True,correct=False,error_type="InvalidAnswerSchema")
    assert recovery.complete_triplet(rows)


import hashlib
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest


class FakeClient:
    def __init__(self, **kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass


def seed_report(path, rows):
    data={'base_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
          'judge_model':'gpt-6-luna','generation':{
              'answer_prompt_sha256':hashlib.sha256(recovery.m0.ANSWER_PROMPT.encode()).hexdigest(),
              'judge_prompt_sha256':hashlib.sha256(recovery.m0.JUDGE_PROMPT.encode()).hexdigest()},
          'offline':{'cases':[{'id':'recent:0','family':'recent','question':'问','oracle':'事实'}]},
          'answers':rows,'planned_answers':12}
    path.write_text(json.dumps(data))


def patch_pipeline(monkeypatch, calls, *, fail=False):
    monkeypatch.setattr(recovery.m0.EvalConfig,'from_env',lambda:SimpleNamespace(
        base_url='https://fake.invalid',api_key='test-only',judge_model='gpt-6-luna',
        answer_models=('gpt-6-luna','deepseek-v4.1-flash')))
    monkeypatch.setattr(recovery,'AsyncOpenAI',FakeClient)
    async def seed(*args): return {'recent':{}}
    async def assemble(*args): return {'assembly_ms':1,'rendered':'ctx','available_source_ids':[], 'checks':{'isolation':True}}
    async def generate(client,model,case,arm,repetition,context,start):
        calls.append((model,repetition,case['id'],arm))
        row={'model':model,'repetition':repetition,'case_id':case['id'],'family':case['family'],
             'arm':arm,'ok':not fail,'evaluated_context':context,
             'end_to_end_ttft_ms':5000 if not fail else None}
        if not fail:row.update(output={'answer':'test'},citation_ids_valid=True)
        else:row.update(error_type='InternalServerError',http_status=503)
        return row
    async def grade(*args):
        assert not fail
        return {'ok':True,'output':{'grounded':True,'task_satisfied':True,'limitations_preserved':True}}
    async def no_sleep(*args): pass
    monkeypatch.setattr(recovery.m0,'seed_fixtures',seed)
    monkeypatch.setattr(recovery.m0,'assemble',assemble)
    monkeypatch.setattr(recovery.acceptance,'generate_answer',generate)
    monkeypatch.setattr(recovery,'grade',grade)
    monkeypatch.setattr(recovery.asyncio,'sleep',no_sleep)
    monkeypatch.setattr(recovery.m0,'live_summary',lambda rows:{})
    monkeypatch.setattr(recovery.acceptance,'acceptance_metrics',lambda report:{'engineering_thresholds_met':True})


@pytest.mark.asyncio
async def test_recovery_archives_old_attempts_and_never_keeps_only_the_fast_old_arms(tmp_path,monkeypatch):
    path=tmp_path/'data.json'; old=triple(error_arm='B',latency=10); seed_report(path,old)
    calls=[];patch_pipeline(monkeypatch,calls)
    await recovery.run(SimpleNamespace(output=path,health_check=None))
    saved=json.loads(path.read_text())
    assert calls[:3]==[("deepseek-v4.1-flash",0,"recent:0",a) for a in ('A','B','C')]
    assert len(calls)==12 and len(saved['extra_answer_attempts'])==12
    assert saved['primary_answer_attempts']==old
    assert len(saved['answers'])==12 and all(r['end_to_end_ttft_ms']==5000 for r in saved['answers'])
    assert saved['phase']=='completed'


@pytest.mark.asyncio
async def test_persistent_503_stops_after_two_whole_groups_and_keeps_every_failure(tmp_path,monkeypatch):
    path=tmp_path/'data.json';seed_report(path,[])
    calls=[];patch_pipeline(monkeypatch,calls,fail=True)
    with pytest.raises(ValueError,match='channel_still_unavailable'):
        await recovery.run(SimpleNamespace(output=path,health_check=None))
    saved=json.loads(path.read_text())
    assert len(calls)==6 and len(saved['extra_answer_attempts'])==6
    assert saved['phase']=='blocked_channel' and saved['answers']==[]
    assert all(batch['status']=='transport_failed' for batch in saved['answer_recovery_batches'])


def completed_answer_rows():
    cases=[{'id':'recent:0'}]
    return [{'model':model,'repetition':repetition,'case_id':case_id,'family':'recent',
             'arm':arm,'ok':True,'correct':None,'end_to_end_ttft_ms':5000,
             'output':{'answer':'already measured'},'evaluated_context':{},'citation_ids_valid':True}
            for model,repetition,case_id,arm in recovery.acceptance.answer_schedule(cases)]


@pytest.mark.asyncio
async def test_serial_grading_resumes_only_missing_and_keeps_successful_negative_grade(tmp_path,monkeypatch):
    path=tmp_path/'data.json';rows=completed_answer_rows()
    old_grade={'ok':True,'output':{'grounded':True,'task_satisfied':False,'limitations_preserved':True}}
    rows[0].update(correct=False,judge=deepcopy(old_grade),judge_attempts=[deepcopy(old_grade)])
    seed_report(path,rows)
    yield_once=recovery.asyncio.sleep
    answer_calls=[];patch_pipeline(monkeypatch,answer_calls)
    active=maximum=0;graded=[]
    async def grade(client,model,row,case,context):
        nonlocal active,maximum
        active+=1;maximum=max(maximum,active)
        await yield_once(0)
        active-=1;graded.append(key(row))
        return {'ok':True,'output':{'grounded':True,'task_satisfied':True,'limitations_preserved':True}}
    monkeypatch.setattr(recovery,'grade',grade)
    await recovery.run(SimpleNamespace(output=path,health_check=None,judge_concurrency=1))
    saved=json.loads(path.read_text())
    assert answer_calls==[] and maximum==1 and len(graded)==11
    assert key(rows[0]) not in graded
    assert saved['answers'][0]['correct'] is False
    assert saved['answers'][0]['judge_attempts']==[old_grade]
    assert saved['grading_recovery_runs'][-1]['concurrency']==1
    assert [r['output'] for r in saved['answers']]==[r['output'] for r in rows]


@pytest.mark.asyncio
async def test_serial_grading_stops_after_two_consecutive_failures_and_archives_attempts(tmp_path,monkeypatch):
    path=tmp_path/'data.json';rows=completed_answer_rows();seed_report(path,rows)
    answer_calls=[];patch_pipeline(monkeypatch,answer_calls);graded=[]
    async def grade(client,model,row,case,context):
        graded.append(key(row))
        return {'ok':False,'error_type':'InternalServerError','http_status':503}
    monkeypatch.setattr(recovery,'grade',grade)
    with pytest.raises(ValueError,match='judge_channel_still_unavailable'):
        await recovery.run(SimpleNamespace(output=path,health_check=None,judge_concurrency=1))
    saved=json.loads(path.read_text())
    assert answer_calls==[] and len(graded)==2
    assert saved['phase']=='blocked_judging'
    attempts=[a for r in saved['answers'] for a in r.get('judge_attempts',[])]
    assert len(attempts)==2 and all(a['http_status']==503 for a in attempts)
    assert saved['primary_answer_attempts']==rows

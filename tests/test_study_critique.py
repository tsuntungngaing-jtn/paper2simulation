"""Replay and veto boundaries for response-driven study designs. No native launch."""
import time
from unittest.mock import patch

import pytest

from server import research_agent, science_workflow as wf


PRELIMINARY = dict(action="default",field="",value=0,query="pressure drop",
                   reason="Check pressure taps and the inlet area")
REVIEW = dict(choice="design",citation="E1",field="",value=0,
              reason="Compare pressure loss at fixed flow and fixed taps",
              hypothesis="A narrow entrance accelerates the flow",
              alternative="The outlet pressure span includes a recovery zone",
              prediction="Increasing width reduces the measured pressure drop",
              falsifier="The reopened pressure difference remains unchanged or rises",
              next_check="Compare signed inlet flow and both static pressure averages",
              limitation="Applies only for unchanged tap locations")
STUDY = dict(research_agent=True,trial_policy="response-v1",parameter_learning="study-v3")


def run(folder,answer=REVIEW,*,cfg=STUDY,replay=False,first=PRELIMINARY,prior=None,redirect=False):
    scores={"dp":dict(actual=12,reference=10,unit="Pa",definition="pressure drop",
                      source="Figure A",status="FAIL")}
    trial=dict(asset="original",point={"width":1},decision="KEEP",residuals={"dp":2},scores=scores)
    out=dict(history=[trial],best=trial)
    note=dict(asset=trial["asset"],submission_ns=1,unresolved=[],domains=["flow"],failures=[],
              scores=scores,paper_matches=[],knowledge={},locked={},
              fields={"width":dict(action="ASSUMPTION",bounds=[0.5,3])},
              design=dict(method="MC_EHVI",sources=[],stage="local_global"))
    if prior:
        out["decisions"]=[prior]
    if redirect:
        note["numerical_redirect"]={"excluded":"stalled"}
        out["history"].append(dict(asset="stalled",point={"width":2.5},decision="INVALID"))
    with patch.object(research_agent,"consult",side_effect=[] if replay else [first,answer]) as calls:
        result=research_agent.respond(folder,dict(improvement=cfg),folder,{},note,out,
                {"width":1.5},"MC_EHVI","contract",time.time_ns()+10**10,replay)
    return result,note,calls


def test_design_and_feedback(tmp_path):
    result,note,calls=run(tmp_path)
    assert result==({"width":1.5},"MC_EHVI")
    assert calls.call_count==2
    assert note["agent"]["applied"] and note["agent"]["effective"]["action"]=="design"
    review=note["study_review"]
    assert review["evidence"]["id"]==note["round_review"]["references"][0]["id"]
    assert review["evidence"]["locator"]
    assert all(review[k]==REVIEW[k] for k in ("hypothesis","alternative","prediction","falsifier","next_check"))
    replayed,receipt,calls=run(tmp_path,replay=True)
    assert replayed==result and receipt==note and not calls.called
    path=tmp_path/"previous.json"
    path.write_text(wf.encode(dict(note,point=result[0])),encoding="utf8")
    _,_,calls=run(tmp_path,prior=path)
    response=calls.call_args_list[0].args[0]["previous_hypothesis"]
    assert response["next_check"]==REVIEW["next_check"]
    assert response["applied"]==result[0] and response["actual"]=={"dp":2}


def test_alternative_links_excerpt_to_physical_card(tmp_path):
    result,note,_=run(tmp_path,dict(REVIEW,choice="trial",field="width",value=2))
    assert result==({"width":2},"AGENT_TRIAL")
    assert note["agent"]["linked_evidence"]==[note["study_review"]["evidence"]["id"]]


@pytest.mark.parametrize("answer",[
    dict(REVIEW,choice="abstain"), OSError("review unavailable"), None, {}, dict(REVIEW,value=float("nan")),
    dict(REVIEW,citation="E99"), dict(REVIEW,field="width"), dict(REVIEW,falsifier=" "),
    dict(REVIEW,choice="trial",field="width",value=1),
    dict(REVIEW,choice="trial",field="width",value=4),
    dict(REVIEW,choice="trial",field="unlisted",value=2),
])
def test_no_fallback_to_unreviewed_design(tmp_path,answer):
    result,note,_=run(tmp_path,answer)
    assert result==(None,"HOLD_AGENT_REVIEW")
    assert not note["agent"]["applied"] and "study_review" not in note


def test_alternative_must_match_round_source(tmp_path):
    result,note,_=run(tmp_path,dict(REVIEW,choice="trial",field="width",value=2),
                      first=dict(PRELIMINARY,query="bulk temperature"))
    assert result==(None,"HOLD_AGENT_REVIEW") and note["agent"]["linked_evidence"]==[]


def test_stalled_response_does_not_skip_review(tmp_path):
    result,note,calls=run(tmp_path,dict(REVIEW,choice="abstain"),redirect=True)
    assert result==(None,"HOLD_AGENT_REVIEW")
    assert calls.call_args.args[0]["context"]["observed_changes"]==[dict(point={"width":1},signed={"dp":2})]


def test_historical_replay_only(tmp_path):
    old={k:REVIEW[k] for k in ("choice","citation","field","value","reason","prediction","limitation")}
    historical,note,_=run(tmp_path,old,cfg=dict(STUDY,trial_policy="legacy"))
    assert historical==({"width":1.5},"MC_EHVI") and "study_review" not in note
    replayed,receipt,calls=run(tmp_path,replay=True)
    assert replayed==historical and receipt==note and not calls.called
    result,_,calls=run(tmp_path,dict(REVIEW,choice="abstain"))
    assert result==(None,"HOLD_AGENT_REVIEW") and calls.call_count==2

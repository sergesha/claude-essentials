"""Assembly operates on selected source state and never on a live Wiki."""
import hashlib
from pathlib import Path
import json

import pytest

from knowledge_atlas.contracts import AtlasError
from knowledge_atlas.core.source_intake import CaptureRequest, CaptureEvent, CaptureResult, SourceAsset
from knowledge_atlas.core.connector_capture import CaptureBatch

TIME="2026-12-10T10:00:00Z"
BASE="a"*40


def test_direct_text_retains_identity_time_and_exact_bytes(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    raw="Example\r\nБ"
    previous={"wiki":{"sources":[{"id":"existing","filename":"old.txt","source_id":"s",
                "name":"old.md","content":raw,"sha256":hashlib.sha256(raw.encode()).hexdigest(),
                "recorded_at":"2026-12-01T00:00:00Z","valid_to":None}]}}
    result=assemble_sources(previous,[{"source_id":"s","name":"renamed.md","content":raw}],[],(),
                            project_id="project",selected=BASE,recorded_at=TIME,evidence=tmp_path)
    assert result.source_set.canonical[0].text==raw
    row=result.source_records[0]
    assert row["id"]=="existing" and row["filename"]=="old.txt" and row["name"]=="renamed.md"
    assert row["valid_to"] is None and row["recorded_at"]=="2026-12-01T00:00:00Z"
    assert result.source_set.raw_assets[row["sha256"]]==raw.encode()
    assert result.removed_sources==()


def batch(op="upsert", *, revision="1", raw=b"demo", previous=None, next_checkpoint="1"):
    req=CaptureRequest("connector","custom-mcp","configured","project",BASE,previous,None,None)
    asset=SourceAsset("s","doc.txt","text/plain",raw,{}) if op!="tombstone" else None
    ev=CaptureEvent("item",revision,"s",op,{"item":"item"},asset,b'{"item":"item"}')
    return CaptureBatch(CaptureResult(req,"batch",True,next_checkpoint,(ev,)),b'{"events":[]}')


def test_equal_direct_and_connector_route_one_source(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    result=assemble_sources({},[{"source_id":"s","name":"doc.txt","content":"demo"}],[],(batch(),),
                           project_id="project",selected=BASE,recorded_at=TIME,evidence=tmp_path)
    assert len(result.source_records)==1 and len(result.source_set.routes)==2
    assert result.source_records[0]["content"]=="demo"
    assert result.source_set.checkpoints=={"connector":"1"}


def test_divergent_explicit_identity_stops_before_authoring(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    with pytest.raises(AtlasError,match="capture_unresolved"):
        assemble_sources({},[{"source_id":"s","name":"doc.txt","content":"different"}],[],(batch(),),
                         project_id="project",selected=BASE,recorded_at=TIME,evidence=tmp_path)
    assert (tmp_path/"source-intake"/"capture-status.json").is_file()


def retained(result):
    from knowledge_atlas.core.source_retention import capture_payload
    return {"wiki":{"sources":list(result.source_records)},
            "source_capture":capture_payload(result.source_set,result.source_records),
            "originals":dict(result.source_set.raw_assets)}


def test_capture_must_match_exact_selected_project_and_content(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    with pytest.raises(AtlasError,match="invalid_request"):
        assemble_sources({},[],[],(batch(),),project_id="other",selected=BASE,
                         recorded_at=TIME,evidence=tmp_path)


def test_explicit_withdrawal_keeps_provider_history_noop_then_new_revision_reinstates(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    first=assemble_sources({},[],[],(batch(),),project_id="project",selected=BASE,
                           recorded_at=TIME,evidence=tmp_path/"a")
    second=assemble_sources(retained(first),[],["s"],(),project_id="project",selected=BASE,
                            recorded_at=TIME,evidence=tmp_path/"b")
    assert second.source_records==() and second.source_set.routes[0]["active"] is True
    third=assemble_sources(retained(second),[],[],(batch(previous="1",next_checkpoint="1"),),
                           project_id="project",selected=BASE,recorded_at=TIME,evidence=tmp_path/"c")
    assert third.source_records==()
    fourth=assemble_sources(retained(third),[],[],(batch(revision="2",raw=b"new",previous="1",next_checkpoint="2"),),
                            project_id="project",selected=BASE,recorded_at=TIME,evidence=tmp_path/"d")
    assert fourth.source_records[0]["content"]=="new"


def test_failed_attempt_dispute_survives_independent_retry(tmp_path):
    from knowledge_atlas.core.source_pipeline import assemble_sources
    from dataclasses import replace
    from knowledge_atlas.core.git_store import GitStore
    store = GitStore(tmp_path / 'project')
    initial = store.snapshot({'sources': [], 'pages': [], 'references': []}, {'statements': []}, {}, recorded_at=TIME)
    project = initial['package_id']
    def submit(name, *events):
        first = batch(revision=events[0][0], raw=events[0][1])
        delivery = CaptureBatch(CaptureResult(replace(first.result.request, project_id=project), "delta", True, "2",
            tuple(batch(revision=v, raw=b).result.events[0] for v, b in events)), b"delta")
        return assemble_sources({}, [], [], (delivery,), project_id=project, selected=BASE,
                                recorded_at=TIME, evidence=tmp_path/name, store=store)
    with pytest.raises(AtlasError, match="capture_unresolved"):
        submit("first", ("2", b"A"), ("2", b"B"))
    with pytest.raises(AtlasError, match="capture_unresolved"):
        submit("retry", ("2", b"B"))
    assert submit("fixed", ("3", b"C")).source_records[0]["content"] == "C"

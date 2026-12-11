"""Original capture is pinned with the source module, never a mutable cache."""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from knowledge_atlas.core.git_store import GitStore, git
from knowledge_atlas.core.source_intake import CanonicalSource, SourceSet

FIX = Path(__file__).parent / "fixtures/evidence/wiki-current.json"
TIME = "2026-12-10T10:00:00Z"


def make_set(wiki,commit,first_asset=None,*,store):
    from knowledge_atlas.core.source_intake import SourceAsset
    from knowledge_atlas.core.source_render import render_source
    from knowledge_atlas.core.source_pipeline import _direct
    originals={};canonical=[];routes=[]
    for i,row in enumerate(wiki['sources']):
        temporal={k:row.get(k) for k in ('source_time','valid_from','valid_to')}
        asset=first_asset if i==0 and first_asset is not None else SourceAsset(
            row['source_id'],row.get('name') or row['filename'],'text/plain',row['content'].encode('utf-8'),temporal)
        row.setdefault('name',asset.name)
        originals[asset.sha256]=asset.raw
        canonical.append(render_source(asset));routes.append(_direct(asset))
    return SourceSet(json.loads(git(store.root,'show',commit+':package.json'))['package_id'],commit,originals,tuple(canonical),tuple(routes),(),{})


def document_asset(row,subject):
    from io import BytesIO
    from docx import Document
    from knowledge_atlas.core.source_intake import SourceAsset
    doc=Document();doc.add_paragraph('Evidence remains unchanged.');doc.core_properties.subject=subject
    stream=BytesIO();doc.save(stream)
    return SourceAsset(row['source_id'],'original.docx',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',stream.getvalue(),
        {k:row.get(k) for k in ('source_time','valid_from','valid_to')})


def test_capture_originals_retained_with_exact_historical_versions(tmp_path):
    store = GitStore(tmp_path/"project")
    wiki = json.loads(FIX.read_text())
    from knowledge_atlas.core.source_render import render_source
    first_asset=document_asset(wiki["sources"][0],"first metadata")
    wiki["sources"][0]["name"]=first_asset.name
    wiki["sources"][0]["content"]=render_source(first_asset).text
    wiki["sources"][0]["sha256"]=hashlib.sha256(wiki["sources"][0]["content"].encode()).hexdigest()
    legacy = store.snapshot(wiki, {"statements":[]}, {}, recorded_at=TIME)["commit"]
    selected = make_set(wiki,legacy, first_asset,store=store)
    first = store.snapshot(wiki, {"statements":[]}, {}, recorded_at=TIME, source_set=selected)["commit"]
    saved = store.read(first)
    assert saved["originals"] == dict(selected.raw_assets)
    assert saved["source_capture"]["evidence_identity"] == selected.evidence_identity
    assert saved["source_capture"]["semantic_identity"] == selected.semantic_identity
    assert saved["sources"] == store.read(legacy)["sources"]
    assert "source_capture" not in store.read(legacy)
    next_set=make_set(wiki, first, document_asset(wiki["sources"][0],"second metadata"),store=store)
    second=store.snapshot(wiki, {"statements":[]}, {}, recorded_at="2026-12-10T11:00:00Z",
                          source_set=next_set)["commit"]
    assert store.read(second)["originals"] == dict(next_set.raw_assets)
    assert store.read(first)["originals"] == dict(selected.raw_assets)
    assert selected.semantic_identity==next_set.semantic_identity
    assert selected.evidence_identity!=next_set.evidence_identity


def test_ordinary_snapshot_retains_capture_but_cannot_silently_drop_lineage(tmp_path):
    store=GitStore(tmp_path/"project")
    wiki=json.loads(FIX.read_text())
    legacy=store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME)["commit"]
    source_set=make_set(wiki,legacy,store=store)
    first=store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME,source_set=source_set)["commit"]
    second=store.snapshot(wiki,{"statements":[]},{"feedback":"context"},recorded_at=TIME)["commit"]
    assert store.read(second)["source_capture"]==store.read(first)["source_capture"]
    assert store.read(second)["originals"]==store.read(first)["originals"]
    altered=copy.deepcopy(wiki)
    altered["sources"][0]["content"]="inconsistent"
    altered["sources"][0]["sha256"]=hashlib.sha256(b"inconsistent").hexdigest()
    before=git(store.root,"show-ref")
    with pytest.raises(ValueError,match="capture"):
        store.snapshot(altered,{"statements":[]},{},recorded_at=TIME)
    assert git(store.root,"show-ref")==before


def test_capture_manifest_cannot_map_to_an_unretained_original(tmp_path):
    store=GitStore(tmp_path/"project")
    wiki=json.loads(FIX.read_text())
    legacy=store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME)["commit"]
    selected=make_set(wiki,legacy,store=store)
    from dataclasses import replace
    source=replace(selected.canonical[0],origin_map=({"original_sha256":"0"*64,"line":1},))
    bad=replace(selected,canonical=(source,*selected.canonical[1:]))
    before=git(store.root,"show-ref")
    with pytest.raises(ValueError,match="capture"):
        store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME,source_set=bad)
    assert git(store.root,"show-ref")==before


def test_tampered_original_leaf_is_rejected_before_new_snapshot(tmp_path):
    from knowledge_atlas.core.git_store import _commit
    store=GitStore(tmp_path/"project")
    wiki=json.loads(FIX.read_text())
    legacy=store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME)["commit"]
    selected=make_set(wiki,legacy,store=store)
    first=store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME,source_set=selected)["commit"]
    source_repo=store.base/"modules"/"sources"
    original=next((source_repo/"originals").iterdir())
    original.write_bytes(b"broken original")
    _commit(source_repo,"Fixture: invalid original")
    before=git(store.root,"show-ref"),git(source_repo,"show-ref")
    with pytest.raises(ValueError,match="original asset digest"):
        store.snapshot(wiki,{"statements":[]},{},recorded_at=TIME,source_set=make_set(wiki,first,store=store))
    assert (git(store.root,"show-ref"),git(source_repo,"show-ref"))==before


def test_candidate_snapshot_preserves_exact_binary_without_breaking_text():
    import base64
    from knowledge_atlas.actions.decisions import _json_snapshot
    raw=b'\xff\x01\x00'
    digest=hashlib.sha256(raw).hexdigest()
    value=_json_snapshot({'sources':{'old.txt':b'legacy text'},'originals':{digest:raw}})
    assert value['sources']=={'old.txt':'legacy text'}
    assert base64.b64decode(value['originals'][digest]['original_b64'])==raw
    json.dumps(value)

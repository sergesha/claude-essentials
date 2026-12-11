"""Public input remains compatible; originals and connector selections are explicit."""
import base64

import pytest

from knowledge_atlas.api_models import parse_request
from knowledge_atlas.contracts import AtlasError

TIME = "2026-12-10T10:00:00Z"


def submit(sources=(), captures=()):
    payload = {"sources": list(sources), "recorded_at": TIME}
    if captures:
        payload["captures"] = list(captures)
    return parse_request("sources.submit", {"payload": payload})


def test_public_original_descriptor_retains_exact_encoded_bytes_and_temporal_fields():
    original = {"source_id": "pdf-1", "name": "manual.pdf", "media_type": "application/pdf",
                "original_b64": "AP9QREY=", "valid_to": None}
    request = submit([original])
    assert request.payload["sources"] == [original]
    assert base64.b64decode(request.payload["sources"][0]["original_b64"]) == b"\x00\xffPDF"


def test_text_descriptor_unchanged_with_unicode_and_explicit_null():
    source = {"source_id": "text-1", "name": "note.md", "content": "Пример\r\n☀",
              "valid_to": None}
    assert submit([source]).payload["sources"] == [source]


@pytest.mark.parametrize("changes", [
    {"content": "extra"},
    {"original_b64": "bad*"},
    {"original_b64": ""},
    {"media_type": ""},
    {"media_type": None},
])
def test_invalid_binary_descriptors_rejected(changes):
    original = {"source_id": "pdf-1", "name": "manual.pdf", "media_type": "application/pdf",
                "original_b64": "AP9QREY=", **changes}
    with pytest.raises(AtlasError, match="invalid_request"):
        submit([original])


def test_connector_selection_is_explicit_and_has_no_executable_configuration():
    sel = {"route_id": "docs.git", "requested_revision": "a" * 40}
    assert submit(captures=[sel]).payload["captures"] == [sel]
    for invalid in [{"route_id": ""}, {"route_id": "docs", "command": "anything"},
                    {"route_id": "docs", "transport": {"command": "anything"}}]:
        with pytest.raises(AtlasError, match="invalid_request"):
            submit(captures=[invalid])


def test_binary_source_supported_by_revision_schema():
    original = {"source_id": "pdf-1", "name": "manual.pdf", "media_type": "application/pdf", "original_b64": "AP9QREY="}
    payload = {"candidate": "a" * 40, "actor": "reviewer", "kind": "human", "reason": "correction",
               "decided_at": TIME, "sources": [original]}
    assert parse_request("candidate.revise", {"payload": payload}).payload["sources"] == [original]


def test_source_asset_decodes_text_and_original_without_losing_bytes():
    from knowledge_atlas.core.source_intake import decode_source
    text = decode_source({"source_id": "s", "name": "note.md", "content": "A\r\nБ", "valid_from": None})
    assert text.raw == b"A\r\n\xd0\x91"
    assert text.temporal == {"valid_from": None}
    assert text.sha256 == __import__("hashlib").sha256(b"A\r\n\xd0\x91").hexdigest()
    original = decode_source({"source_id": "bin", "name": "manual.pdf", "media_type": "application/pdf", "original_b64": "AP9QREY="})
    assert original.raw == b"\x00\xffPDF" and original.media_type == "application/pdf"
    assert original.source_id == "bin" and original.name == "manual.pdf"
    with pytest.raises(AtlasError, match="invalid_request"):
        decode_source({"source_id": "bin", "name": "manual.pdf", "media_type": "application/pdf",
                       "original_b64": "AP9QREY=", "content": "fake"})


def test_capture_bound_to_configured_route_selected_state_and_previous_checkpoint():
    from knowledge_atlas.core.source_intake import bind_capture_requests
    routes = {"docs": {"connector_kind": "git-repo", "configured_route_ref": "local-docs"}}
    selections = [{"route_id": "docs", "requested_revision": "b" * 40}]
    request, = bind_capture_requests(selections, routes, project_id="project",
                                     content_commit="a" * 40,
                                     previous_checkpoints={"docs": "c" * 40})
    assert (request.route_id, request.connector_kind, request.configured_route_ref) == ("docs", "git-repo", "local-docs")
    assert (request.project_id, request.content_commit, request.previous_checkpoint, request.requested_revision) == (
        "project", "a" * 40, "c" * 40, "b" * 40)
    for invalid in [[{"route_id": "unknown"}], selections + selections,
                    [{"route_id": "docs", "command": "unapproved"}]]:
        with pytest.raises(AtlasError, match="invalid_request"):
            bind_capture_requests(invalid, routes, project_id="project", content_commit="a" * 40,
                                  previous_checkpoints={"docs": "c" * 40})


def test_capture_result_requires_explicit_events_and_preserves_raw_envelope():
    from knowledge_atlas.core.source_intake import CaptureEvent, CaptureRequest, CaptureResult, decode_source
    request = CaptureRequest("route", "custom-mcp", "local", "atlas", "a"*40, None, None, None)
    asset = decode_source({"source_id": "canonical", "name": "note.md", "content": "Hello"})
    upsert = CaptureEvent("item", "1", "canonical", "upsert", {"item": "item"}, asset, b'{"text":"Hello"}')
    tombstone = CaptureEvent("gone", "2", "old", "tombstone", {"item": "gone"}, None, b'{"deleted":true}')
    result = CaptureResult(request, "batch", True, "checkpoint", (upsert, tombstone))
    assert result.events[0].asset.raw == b"Hello" and result.events[0].raw_envelope == b'{"text":"Hello"}'
    assert result.events[1].asset is None and result.next_checkpoint == "checkpoint"
    with pytest.raises(ValueError, match="asset"):
        CaptureEvent("item", "1", "canonical", "upsert", {}, None, b"{}")
    with pytest.raises(ValueError, match="asset"):
        CaptureEvent("item", "1", "canonical", "tombstone", {}, asset, b"{}")


def test_source_set_distinguishes_semantic_and_original_evidence_identity():
    import hashlib
    from knowledge_atlas.core.source_intake import CanonicalSource, SourceSet

    def sources(raw, *, text="Meaning", temporal=None):
        digest = hashlib.sha256(raw).hexdigest()
        canonical = CanonicalSource("s", "sources/s.txt", text, temporal or {}, (digest,),
                                    "test-renderer-1", ({"line": 1, "original_sha256": digest},))
        return SourceSet("atlas", "a"*40, {digest: raw}, (canonical,),
                         ({"route_id": "r", "original_sha256": digest},), (), {"r": "1"})

    old = sources(b"binary-1")
    new = sources(b"binary-2")
    assert old.semantic_identity == new.semantic_identity
    assert old.evidence_identity != new.evidence_identity
    assert old.semantic_identity != sources(b"binary-1", text="Different").semantic_identity
    assert old.semantic_identity != sources(b"binary-1", temporal={"valid_to": TIME}).semantic_identity

    bad = CanonicalSource("s", "sources/s.txt", "Meaning", {}, ("0"*64,), "test-renderer-1", ())
    with pytest.raises(ValueError, match="original"):
        SourceSet("atlas", "a"*40, {}, (bad,), (), (), {})


def test_unknown_capture_does_not_fall_through_to_empty_native_candidate(tmp_path, monkeypatch):
    from knowledge_atlas.native_pipeline import execute_native
    from knowledge_atlas.contracts import ServiceContext
    from knowledge_atlas.core.git_store import git
    from test_project_registry import create_project
    path = tmp_path / "atlas"
    service = tmp_path / "service"
    atlas_id = create_project(ServiceContext(service), path)
    before = git(path / "atlas", "show-ref")

    def unexpected_provider(**_):
        pytest.fail("unknown capture route must not reach model or authoring")
    monkeypatch.setattr("knowledge_atlas.core.model_config.ConfiguredModels", unexpected_provider)
    with pytest.raises(AtlasError, match="invalid_request"):
        execute_native({"service_root": str(service), "vector_cache": str(service / "vectors"),
                        "atlas_path": str(path), "evidence": str(tmp_path / "evidence"),
                        "configuration": {}, "request": {"action": "sources.submit", "atlas_id": atlas_id,
                        "payload": {"recorded_at": TIME, "captures": [{"route_id": "not-configured"}]}}})
    assert git(path / "atlas", "show-ref") == before


def test_internal_dto_rejects_invalid_constructor_data_and_defends_metadata():
    from knowledge_atlas.core.source_intake import CaptureEvent, CaptureRequest, SourceAsset
    with pytest.raises(ValueError, match="original bytes"):
        SourceAsset("source", "name", "text/plain", "text", {})
    with pytest.raises(ValueError, match="temporal"):
        SourceAsset("source", "name", "text/plain", b"text", {"nonsense": 1})
    with pytest.raises(ValueError, match="selected base"):
        CaptureRequest("route", "unknown", "local", "atlas", "not-commit", None, None, None)
    asset = SourceAsset("source", "name", "text/plain", b"text", {"valid_to": None})
    with pytest.raises(ValueError, match="locator"):
        CaptureEvent("item", "1", "source", "upsert", {}, asset, b"{}")
    with pytest.raises(ValueError, match="envelope"):
        CaptureEvent("item", "1", "source", "upsert", {"item": "item"}, asset, b"")
    locator = {"item": "item", "revision": {"value": "1"}}
    event = CaptureEvent("item", "1", "source", "upsert", locator, asset, b"{}")
    locator["revision"]["value"] = "2"
    assert event.locator["revision"]["value"] == "1"
    with pytest.raises(TypeError):
        event.locator["item"] = "changed"


def test_binary_source_supported_by_knowledge_revision_schema():
    original = {"source_id": "pdf-1", "name": "manual.pdf", "media_type": "application/pdf", "original_b64": "AP9QREY="}
    payload = {"record_id": "record", "actor": "reviewer", "reason": "correction",
               "recorded_at": TIME, "sources": [original]}
    assert parse_request("knowledge.revise", {"payload": payload}).payload["sources"] == [original]


def test_source_set_rejects_non_file_path_and_unhashable_metadata():
    from knowledge_atlas.core.source_intake import CanonicalSource, SourceSet
    import hashlib
    raw = b"source"
    digest = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="safe path"):
        CanonicalSource("s", ".", "source", {}, (digest,), "r", ())
    source = CanonicalSource("s", "s.txt", "source", {}, (digest,), "r", ())
    for routes,decisions,checkpoints in [(("route",), (), {}),
                                        ((), ("decision",), {}),
                                        ((), (), {"route": 1}),
                                        (({"revision": float("nan")},), (), {})]:
        with pytest.raises(ValueError):
            SourceSet("atlas", "a"*40, {digest: raw}, (source,), routes, decisions, checkpoints)


def test_malformed_configured_routes_fail_as_domain_error():
    from knowledge_atlas.core.source_intake import bind_capture_requests
    with pytest.raises(AtlasError, match="invalid_request"):
        bind_capture_requests([{"route_id": "r"}], [], project_id="atlas",
                              content_commit="a"*40, previous_checkpoints={})

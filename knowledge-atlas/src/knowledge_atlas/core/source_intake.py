"""Source intake contracts shared by the native producer and capture adapters.

Bytes and provider selections are validated independently of Wiki authoring.
The selected project/content and connector configuration come from Atlas, not
from executable instructions in a submission.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
from types import MappingProxyType
import re
from typing import Mapping

from pydantic import TypeAdapter, ValidationError

from ..api_models import CaptureSelection, SourceInput, OriginalSource
from ..contracts import AtlasError

_SOURCE = TypeAdapter(SourceInput)
_SELECTION = TypeAdapter(list[CaptureSelection])
_TEMPORAL = ('source_time', 'valid_from', 'valid_to')


def json_value(value):
    if isinstance(value, Mapping):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


def _freeze(value):
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError('metadata keys must be strings')
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(item) for item in value)
    if type(value) is float and not math.isfinite(value):
        raise ValueError("metadata float must be finite")
    if value is None or type(value) in (str, bool, int, float):
        return value
    raise ValueError('metadata must be JSON-compatible')


def _digest(value):
    return hashlib.sha256(json.dumps(json_value(value), ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _temporal(value):
    if (not isinstance(value, Mapping) or set(value) - set(_TEMPORAL)
            or any(item is not None and not isinstance(item, str) for item in value.values())):
        raise ValueError('invalid source temporal metadata')
    return _freeze(value)


def _identity(value):
    return isinstance(value, str) and bool(value.strip())


def _commit(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',value)


def _path(value):
    if not isinstance(value,str) or not value or '\\' in value:
        return False
    path=PurePosixPath(value)
    return bool(path.parts) and not path.is_absolute() and path.as_posix()==value and all(s not in ('','.','..') for s in path.parts)



@dataclass(frozen=True)
class SourceAsset:
    source_id: str
    name: str
    media_type: str
    raw: bytes
    temporal: dict

    def __post_init__(self):
        if not _identity(self.source_id) or not _identity(self.name) or not _identity(self.media_type):
            raise ValueError('source asset requires identity, name and media type')
        if not isinstance(self.raw, bytes):
            raise ValueError('source asset requires original bytes')
        object.__setattr__(self, 'temporal', _temporal(self.temporal))

    @property
    def sha256(self):
        return hashlib.sha256(self.raw).hexdigest()


def decode_source(item) -> SourceAsset:
    """Decode an exact original, without treating binary bytes as UTF-8."""
    try:
        model = _SOURCE.validate_python(item)
        if not model.source_id or not model.name or Path(model.name).name != model.name or model.name in ('.', '..'):
            raise ValueError('source_id and a plain source name are required')
        raw = (base64.b64decode(model.original_b64, validate=True)
               if isinstance(model, OriginalSource) else model.content.encode('utf-8'))
        return SourceAsset(model.source_id, model.name,
                           model.media_type if isinstance(model, OriginalSource) else 'text/plain',
                           raw, {key: getattr(model, key) for key in _TEMPORAL if key in model.model_fields_set})
    except (ValidationError, TypeError, ValueError, UnicodeError) as error:
        raise AtlasError('invalid_request', str(error), 400) from error


@dataclass(frozen=True)
class CaptureRequest:
    route_id: str
    connector_kind: str
    configured_route_ref: str
    project_id: str
    content_commit: str
    previous_checkpoint: str | None
    requested_revision: str | None
    cursor: str | None

    def __post_init__(self):
        if (not all(_identity(v) for v in (self.route_id, self.configured_route_ref, self.project_id))
                or self.connector_kind not in ('git-repo', 'custom-mcp') or not _commit(self.content_commit)):
            raise ValueError('capture requires configured route and selected base')
        if any(x is not None and not isinstance(x,str) for x in
               (self.previous_checkpoint,self.requested_revision,self.cursor)):
            raise ValueError('capture revision/checkpoint must be strings')


def bind_capture_requests(selections, configured_routes: Mapping, *, project_id: str,
                          content_commit: str, previous_checkpoints: Mapping) -> tuple[CaptureRequest, ...]:
    """Bind explicit route requests to trusted config and an exact selected base."""
    try:
        selected = _SELECTION.validate_python(selections)
        if not isinstance(configured_routes, Mapping) or not isinstance(previous_checkpoints, Mapping):
            raise ValueError("capture configuration and checkpoints must be mappings")
        if not isinstance(project_id, str) or not project_id or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', content_commit):
            raise ValueError('capture requires selected project and exact content commit')
        result = []
        seen = set()
        for selection in selected:
            route_id = selection.route_id
            if route_id == 'atlas:direct':
                raise ValueError('reserved direct-source route')
            if route_id in seen:
                raise ValueError('duplicate capture route')
            seen.add(route_id)
            route = configured_routes.get(route_id)
            if not isinstance(route, Mapping):
                raise ValueError('unknown configured capture route: ' + route_id)
            kind, reference = route.get('connector_kind'), route.get('configured_route_ref')
            if kind not in ('git-repo', 'custom-mcp') or not isinstance(reference, str) or not reference:
                raise ValueError('unsupported configured capture route: ' + route_id)
            checkpoint = previous_checkpoints.get(route_id)
            if checkpoint is not None and not isinstance(checkpoint, str):
                raise ValueError('invalid retained capture checkpoint')
            result.append(CaptureRequest(route_id, kind, reference, project_id, content_commit,
                                         checkpoint, selection.requested_revision, selection.cursor))
        return tuple(result)
    except (ValidationError, TypeError, ValueError) as error:
        raise AtlasError('invalid_request', str(error), 400) from error


@dataclass(frozen=True)
class CaptureEvent:
    item_id: str
    revision: str
    logical_source_id: str
    operation: str
    locator: dict
    asset: SourceAsset | None
    raw_envelope: bytes

    def __post_init__(self):
        if not all(isinstance(v, str) and v for v in (self.item_id, self.revision, self.logical_source_id)):
            raise ValueError('capture event requires explicit item, revision and source identity')
        if self.operation not in ('upsert', 'rename', 'tombstone'):
            raise ValueError('unsupported capture event operation')
        if self.operation == 'tombstone':
            if self.asset is not None:
                raise ValueError('tombstone has no current source asset')
        elif not isinstance(self.asset, SourceAsset) or self.asset.source_id != self.logical_source_id:
            raise ValueError('upsert or rename requires matching source asset')
        if not isinstance(self.locator, Mapping) or not self.locator or not isinstance(self.raw_envelope, bytes) or not self.raw_envelope:
            raise ValueError('capture event requires locator and original envelope bytes')
        object.__setattr__(self, 'locator', _freeze(self.locator))


@dataclass(frozen=True)
class CaptureResult:
    request: CaptureRequest
    batch_id: str
    complete: bool
    next_checkpoint: str | None
    events: tuple[CaptureEvent, ...]

    def __post_init__(self):
        if not isinstance(self.request, CaptureRequest) or not isinstance(self.batch_id, str) or not self.batch_id:
            raise ValueError('capture result requires bound request and batch identity')
        if type(self.complete) is not bool or self.next_checkpoint is not None and not isinstance(self.next_checkpoint, str):
            raise ValueError('capture completion and checkpoint must be explicit')
        if not isinstance(self.events, tuple) or not all(isinstance(event, CaptureEvent) for event in self.events):
            raise ValueError('capture result requires ordered events')

@dataclass(frozen=True)
class CanonicalSource:
    source_id: str
    producer_path: str
    text: str
    temporal: Mapping
    original_digests: tuple[str, ...]
    renderer_id: str
    origin_map: tuple[dict, ...]

    def __post_init__(self):
        if not _identity(self.source_id) or not _path(self.producer_path) or not isinstance(self.text, str):
            raise ValueError('canonical source requires stable identity, safe path and text')
        self.text.encode('utf-8')
        if not _identity(self.renderer_id) or not self.original_digests or any(
                not isinstance(x,str) or not re.fullmatch(r'[0-9a-f]{64}',x) for x in self.original_digests):
            raise ValueError('canonical source requires original digests and renderer identity')
        if not isinstance(self.origin_map, (list,tuple)) or not all(isinstance(row,Mapping) for row in self.origin_map):
            raise ValueError('origin map must contain mapping rows')
        object.__setattr__(self,'temporal',_temporal(self.temporal))
        object.__setattr__(self,'original_digests',tuple(self.original_digests))
        object.__setattr__(self,'origin_map',_freeze(self.origin_map))

    def semantic(self):
        return {'source_id':self.source_id,'producer_path':self.producer_path,
                'text_sha256':hashlib.sha256(self.text.encode('utf-8')).hexdigest(),
                'temporal':{k:self.temporal.get(k) for k in ('source_time','valid_from','valid_to')}}

    def evidence(self):
        return {**self.semantic(),'original_digests':self.original_digests,
                'renderer_id':self.renderer_id,'origin_map':self.origin_map}


@dataclass(frozen=True)
class SourceSet:
    project_id: str
    content_commit: str
    raw_assets: Mapping[str, bytes]
    canonical: tuple[CanonicalSource, ...]
    routes: tuple[dict, ...]
    decisions: tuple[dict, ...]
    checkpoints: Mapping
    lineage_version: int = 1

    def __post_init__(self):
        if not _identity(self.project_id) or not _commit(self.content_commit) or self.lineage_version != 1:
            raise ValueError('source set requires selected project/content and supported lineage version')
        if (not isinstance(self.raw_assets,Mapping) or not isinstance(self.canonical,(list,tuple))
                or not isinstance(self.routes,(list,tuple)) or not all(isinstance(r,Mapping) for r in self.routes)
                or not isinstance(self.decisions,(list,tuple)) or not all(isinstance(r,Mapping) for r in self.decisions)
                or not isinstance(self.checkpoints,Mapping) or any(not isinstance(k,str) or v is not None and not isinstance(v,str) for k,v in self.checkpoints.items())):
            raise ValueError("invalid source set collection shapes")
        assets = dict(self.raw_assets)
        for digest,raw in assets.items():
            if not isinstance(raw,bytes) or hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError('original asset digest mismatch')
        ids=set();paths=set()
        for source in self.canonical:
            if not isinstance(source,CanonicalSource) or source.source_id in ids or source.producer_path.casefold() in paths:
                raise ValueError('duplicate or invalid canonical source')
            if not set(source.original_digests)<=assets.keys():
                raise ValueError('canonical source references missing original asset')
            ids.add(source.source_id);paths.add(source.producer_path.casefold())
        object.__setattr__(self,'raw_assets',MappingProxyType(assets))
        object.__setattr__(self,'canonical',tuple(self.canonical))
        object.__setattr__(self,'routes',_freeze(self.routes))
        object.__setattr__(self,'decisions',_freeze(self.decisions))
        object.__setattr__(self,'checkpoints',_freeze(self.checkpoints))

    @property
    def semantic_identity(self):
        return _digest([s.semantic() for s in sorted(self.canonical,key=lambda x:x.source_id)])

    @property
    def evidence_identity(self):
        return _digest({'version':self.lineage_version,'assets':sorted(self.raw_assets),
                        'canonical':[s.evidence() for s in sorted(self.canonical,key=lambda x:x.source_id)],
                        'routes':self.routes,'decisions':self.decisions,'checkpoints':self.checkpoints})

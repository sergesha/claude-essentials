"""One typed model catalogue for HTTP validation, MCP schemas and Python calls."""
import base64
import binascii
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, TypeAdapter, field_validator
from .contracts import ActionRequest, ActionResult, OperationRecord, AtlasError


class Payload(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)


class Location(Payload):
    path: str


class AtlasCreate(Location):
    ontology_language: Literal["en"] = "en"


class Source(Payload):
    source_id: str
    name: str
    content: str
    source_time: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None


class OriginalSource(Payload):
    source_id: str
    name: str
    media_type: str
    original_b64: str
    source_time: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None

    @field_validator('media_type')
    @classmethod
    def media_nonempty(cls, value):
        if not value.strip() or '/' not in value:
            raise ValueError('original source requires a media type')
        return value

    @field_validator('original_b64')
    @classmethod
    def valid_original(cls, value):
        try:
            raw = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError('original_b64 must be valid base64') from error
        if not raw or base64.b64encode(raw).decode('ascii') != value:
            raise ValueError('original_b64 must encode nonempty bytes canonically')
        return value


class CaptureSelection(Payload):
    route_id: str
    requested_revision: str | None = None
    cursor: str | None = None

    @field_validator('route_id')
    @classmethod
    def route_nonempty(cls, value):
        if not value.strip() or value != value.strip():
            raise ValueError('configured route identity required')
        return value


SourceInput = Source | OriginalSource


class Sources(Payload):
    sources: list[SourceInput] = []
    captures: list[CaptureSelection] = []
    remove_source_ids: list[str] = []
    recorded_at: str


class IncludeSelection(Payload):
    package_id: str
    mount: str
    publication: str


class ConfigurePackages(Payload):
    includes: list[IncludeSelection]


class Candidate(Payload):
    candidate: str


class Decision(Candidate):
    action: Literal['accept','reject']
    actor: str
    kind: Literal['human','synthetic']
    reason: str
    decided_at: str


class Revision(Candidate):
    actor: str
    kind: Literal['human','synthetic']
    reason: str
    decided_at: str
    entries: list[dict[str,Any]] | None = None
    instructions: str | None = None
    captures: list[CaptureSelection] = []
    sources: list[SourceInput] = []
    remove_source_ids: list[str] = []


class TypeDecision(Candidate):
    decision_id: str
    action: Literal['accept','reuse','reject']
    type_id: str | None = None
    actor: str
    reason: str
    recorded_at: str


class NormalizedFilter(Payload):
    type_scope: str
    kind: Literal['number','calendar','instant','text']
    unit: str | None = None
    scale_power: int | None = None
    precision: str | None = None
    uncertainty: Literal['exact','approximate'] = 'exact'
    eq: str | None = None
    gt: str | None = None
    ge: str | None = None
    lt: str | None = None
    le: str | None = None


class Search(Payload):
    query: str | None = None
    normalized_filter: NormalizedFilter | None = None
    mode: Literal['vector','fts','hybrid'] = 'hybrid'
    count: int = 10
    eligible: list[str] | None = None
    purpose: Literal['research','application'] = 'research'


class Evidence(Payload):
    record_id: str
    expand: bool = False
    source_archive: bool = True
    depth: int = 1
    limit: int = 100


class Application(Payload):
    record_id: str
    context: dict[str,Any]
    explain: bool = False
    question: str | None = None


class WikiPage(Payload):
    page_id: str


class Question(Payload):
    question: str
    count: int = 5


class Feedback(Payload):
    record_id: str
    applied_publication: str
    raw_report: str
    actor: str
    recorded_at: str


class KnowledgeRevision(Payload):
    record_id: str
    actor: str
    reason: str
    recorded_at: str
    kind: Literal['human','synthetic'] | None = None
    entries: list[dict[str,Any]] | None = None
    instructions: str | None = None
    captures: list[CaptureSelection] = []
    sources: list[SourceInput] = []
    remove_source_ids: list[str] = []


class History(Payload):
    record_id: str | None = None


class Difference(History):
    before: str
    after: str


class Restore(Location):
    archive: str


class Operation(Payload):
    operation_id: str


PAYLOADS = {'wiki.pages':Payload,'wiki.read':WikiPage,'question.ask':Question,'atlas.create':AtlasCreate,'atlas.list':Payload,'atlas.open':Payload,'atlas.status':Payload,
    'packages.inspect':Payload,'packages.configure':ConfigurePackages,'sources.submit':Sources,'candidate.inspect':Candidate,
    'candidate.decide':Decision,'candidate.revise':Revision,'type.decide':TypeDecision,'search':Search,
    'evidence.read':Evidence,'knowledge.apply':Application,'feedback.record':Feedback,
    'knowledge.revise':KnowledgeRevision,'history':History,'diff':Difference,
    'archive.export':Location,'archive.restore':Restore,'operation.read':Operation,'operation.resume':Operation}
MODELS = {name:create_model(name.replace('.','_')+'Request', __config__=ConfigDict(extra='forbid',strict=True),
    action=(Literal[name],name), atlas_id=(str, ...) if name in ('atlas.open', 'packages.configure') else (str|None,None),
    request_id=(str, ...) if name == 'packages.configure' else (str|None,None),
    expected_publication=(str|None, ... if name == 'packages.configure' else None), publication=(str|None,None), as_known_at=(str|None,None),
    valid_at=(str|None,None), payload=(payload, ... if any(f.is_required() for f in payload.model_fields.values())
                                      else Field(default_factory=payload))) for name,payload in PAYLOADS.items()}


class ResumeRequest(MODELS['operation.resume']):
    # Shared Python envelopes serialize absent selectors as null.
    atlas_id: None = None
    expected_publication: None = None
    publication: None = None
    as_known_at: None = None
    valid_at: None = None
    request_id: str


MODELS['operation.resume'] = ResumeRequest


def parse_request(action, body, *, models=MODELS):
    if action not in models:raise AtlasError('unsupported_action',action,422)
    try:
        model=models[action].model_validate(body)
        value=model.model_dump(exclude_unset=True)
        value['action']=action
        return ActionRequest(**value)
    except (ValidationError,TypeError,ValueError) as error:
        raise AtlasError('invalid_request',str(error),400) from error


def schema():
    from . import __version__
    return {'version':__version__,
        'results':{model.__name__:TypeAdapter(model).json_schema() for model in (ActionResult,OperationRecord)},
        'actions':{name:{'input':model.model_json_schema()} for name,model in MODELS.items()}}

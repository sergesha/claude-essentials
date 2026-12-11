"""Evidence/precision guard over actual native Utopia typed helper results.

This module validates a deliberately bounded set of explicit literals. It does
not extract or align knowledge, admit a type, or accept an assertion. The caller
must supply its reviewed type and retained quote; native output is provisional.
Unsupported lexical/semantic context stays raw until further qualification.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import math
import re
import hashlib
import json
import os
from pathlib import Path

from .extract_stage import native

# Only explicit reviewed lexical equivalences; no inferred dimension, exchange
# rate or physical conversion. Unit/magnitude are independent identities.
_MAGNITUDES = {'thousand': 3, 'million': 6, 'billion': 9, 'trillion': 12}
_UNITS = {
    'kg':'kg', 'kilogram':'kg', 'kilograms':'kg',
    'm':'m', 'meter':'m', 'meters':'m', 'metre':'m', 'metres':'m',
    'people':'people', 'person':'people', 'persons':'people',
    'employee':'people', 'employees':'people',
    'usd':'USD', 'us dollar':'USD', 'us dollars':'USD',
    'eur':'EUR', 'euro':'EUR', 'euros':'EUR', 'gbp':'GBP',
    'cny':'CNY', 'jpy':'JPY', '%':'%', 'percent':'%',
}
# Share the canonical lexical contract with the proposal prompt. A known token
# is only eligible when the quote actually establishes compatible units.
DECLARED_UNIT_GUIDANCE = (
    "Write one contiguous canonical unit phrase in the definition using one of: "
    + ", ".join(sorted(set(_UNITS.values())))
    + "; optionally followed by one scale word (" + ", ".join(_MAGNITUDES)
    + "). For example, the syntax is 'UNIT billion', not a unit and scale in separate clauses. "
    "Use a listed unit only when the source establishes it and the definition can preserve meaning; "
    "unknown/incompatible units remain raw. The reviewer must return the exact declared phrase."
)
_SYMBOLS = {'$': 'USD', '€': 'EUR', '£': 'GBP'}
_NUMBER = re.compile(
    r'(?:(?P<approx>about|approximately|approx\.?)[ \t]+)?'
    r'(?P<symbol>[$€£])?[ \t]*(?P<number>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)'
    r'(?:[ \t]+(?P<magnitude>thousand|million|billion|trillion))?'
    r'[ \t]*(?P<unit>[a-zA-Z]+(?:[ \t]+[a-zA-Z]+)?|%)?',
    re.IGNORECASE | re.ASCII,
)
_MONTHS = {name: i for i, names in enumerate((
    ('jan','january'), ('feb','february'), ('mar','march'), ('apr','april'), ('may',),
    ('jun','june'), ('jul','july'), ('aug','august'), ('sep','sept','september'),
    ('oct','october'), ('nov','november'), ('dec','december')), 1) for name in names}
_UNCERTAINTY = re.compile(r'(?:\b(?:about|approximately|approx\.?|at least|at most|more than|less than|over|under|estimated(?: at)?|around|roughly|circa|between|up to|no more than|no fewer than)\s*|[~≈<>≤≥]\s*)$', re.I)


def _raw_text(raw):
    if type(raw) is str:return raw
    if type(raw) is int:return str(raw)
    if type(raw) is float and math.isfinite(raw):return str(raw)
    return None


def _literal_occurrence(raw, quote):
    """Accept exact, complete occurrence rather than a substring in a larger number/name."""
    if not isinstance(quote,str) or not raw:return None
    found=[]
    for m in re.finditer(re.escape(raw),quote):
        a,b=m.span(); before=quote[:a];after=quote[b:]
        if before and raw[0].isalnum() and before[-1].isalnum():continue
        if after and raw[-1].isalnum() and after[0].isalnum():continue
        if raw[0].isdigit() and before and (before[-1] in '+-−$€£/⁄' or re.search(r'\d[.,]$',before)):continue
        if raw[-1].isdigit() and re.match(r'[.,/⁄]\d',after):continue
        found.append((before,after))
    return found[0] if len(found)==1 else None


def _declared(unit):
    if unit is None:return None,0
    if not isinstance(unit,str) or not unit.strip():return None,None
    phrase=re.fullmatch(r'(thousand|million|billion|trillion)s? of (.+)',unit.lower().strip())
    if phrase:
        base=_UNITS.get(phrase[2]);return (base,_MAGNITUDES[phrase[1]]) if base is not None else (None,None)
    tokens=unit.lower().split()
    scale=0
    if tokens[0] in _MAGNITUDES:scale=_MAGNITUDES[tokens.pop(0)]
    elif tokens[-1] in _MAGNITUDES:scale=_MAGNITUDES[tokens.pop()]
    base=_UNITS.get(' '.join(tokens))
    return (base,scale) if base is not None else (None,None)


def _decimal_text(value):
    # Exact (no context-dependent Decimal.normalize quantization). Small bounded
    # lexical grammar prevents unbounded exponent/serialization expansion.
    result=format(value,'f')
    if '.' in result:result=result.rstrip('0').rstrip('.')
    return '0' if result in ('-0','+0') else result


def _guard_number(raw, occurrence, declared_unit, provisional):
    # Explicit parenthesized currency is part of the raw literal, not prose.
    annotation=re.search(r'\s*\((USD|EUR|GBP|CNY|JPY|CAD|AUD|NZD|CHF|HKD|SGD)\)$',raw,re.I)
    annotated=annotation[1].upper() if annotation else None
    m=_NUMBER.fullmatch(raw[:annotation.start()] if annotation else raw)
    if not m:return None,'unsupported_literal'
    source_number=m['number'].replace(',','')
    if len(source_number)>128:return None,'unsupported_precision'
    number=Decimal(source_number)
    magnitude=_MAGNITUDES.get((m['magnitude'] or '').lower(),0)
    suffix=m['unit']
    unit=_UNITS.get(suffix.lower()) if suffix else None
    if suffix and unit is None:return None,'unknown_unit'
    if annotated:
        if unit is not None and unit!=annotated:return None,'incompatible_unit'
        unit=annotated
    if m['symbol']:
        symbol_unit=_SYMBOLS[m['symbol']]
        if unit is not None and unit!=symbol_unit:return None,'incompatible_unit'
        if m['symbol'] in ('$','£') and not (unit==symbol_unit
                or re.search(r'(?<![A-Za-z])'+symbol_unit+r'\s*$',occurrence[0],re.I)
                or re.match(r'\s*\(?'+symbol_unit+r'(?![A-Za-z])',occurrence[1],re.I)):
            return None,'ambiguous_currency'
        currency_codes={'USD','EUR','GBP','CAD','AUD','NZD','CNY','JPY','CHF','HKD','SGD'}
        # Inspect directly adjacent explicit codes; unrelated other currencies in
        # a sentence do not establish or override this amount's denomination.
        adjacent=set()
        if (prefix:=re.search(r'(?<![A-Za-z])([A-Z]{3})\s*$',occurrence[0],re.I)):
            adjacent.add(prefix[1].upper())
        if (suffix_code:=re.match(r'\s*\(?([A-Z]{3})(?![A-Za-z])',occurrence[1],re.I)):
            adjacent.add(suffix_code[1].upper())
        if (adjacent & currency_codes)-{symbol_unit}:return None,'incompatible_unit'
        unit=symbol_unit
    wanted,scale=_declared(declared_unit)
    if scale is None:return None,'unsupported_declared_unit'
    if wanted is not None and unit is None:return None,'missing_unit'
    if unit!=wanted:return None,'incompatible_unit'
    # Verify rather than replace native arithmetic: Decimal is a fidelity
    # comparator, NOT an alternative normalization when native rejected.
    t=number.as_tuple();exact=Decimal((t.sign,t.digits,t.exponent+magnitude-scale))
    if type(provisional) not in (int,float):return None,'invalid_native_result'
    try:
        if not math.isfinite(provisional):return None,'invalid_native_result'
        if Decimal(str(provisional))!=exact:return None,'precision_loss'
    except (InvalidOperation,OverflowError):return None,'invalid_native_result'
    return {'decimal':_decimal_text(exact),'unit':wanted,'scale_power':scale,
            'source_precision':{'decimal_places':max(0,-t.exponent),'scale_power':magnitude},
            'approximate':bool(m['approx'])},None


def _guard_date(raw, value, temporal):
    if not isinstance(value,str) or not isinstance(temporal,dict):return None,'invalid_native_result'
    # Distinguish calendar precision from actual instant; no inferred first day.
    try:
        if re.fullmatch(r'\d{4}',raw):
            date(int(raw),1,1);canonical=raw;precision='year'
        elif re.fullmatch(r'\d{4}-\d{2}',raw):
            date.fromisoformat(raw+'-01');canonical=raw;precision='month'
        elif re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):
            date.fromisoformat(raw);canonical=raw;precision='day'
        elif (m:=re.fullmatch(r'([A-Za-z]+)\.?[ \t]+(\d{4})',raw)) and m[1].lower() in _MONTHS:
            canonical=f'{int(m[2]):04d}-{_MONTHS[m[1].lower()]:02d}'
            date.fromisoformat(canonical+'-01');precision='month'
        elif re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}(?::\d{2}(?::\d{2})?)?',raw):
            return None,'unknown_timezone'
        elif (m:=re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}(?::(\d{2})(?::(\d{2}))?)?(Z|[+-]\d{2}:\d{2})',raw)):
            if raw.endswith('-00:00'):return None,'unknown_timezone'
            if raw[-6:-5] in ('+','-') and (int(raw[-5:-3])>23 or int(raw[-2:])>59):return None,'invalid_timezone'
            dt=datetime.fromisoformat(raw.replace('Z','+00:00'))
            precision='second' if m[2] else 'minute' if m[1] else 'hour'
            utc=dt.astimezone(timezone.utc)
            actual=datetime.fromisoformat(temporal['utc'])
            if value!=raw or temporal.get('precision')!=precision or actual!=utc:
                return None,'precision_loss'
            return {'calendar_or_datetime':raw,'precision':precision,'utc':utc.isoformat(),'approximate':False},None
        else:return None,'unsupported_literal'
    except (ValueError,KeyError,TypeError,OverflowError):return None,'invalid_native_result'
    if temporal.get('precision')!=precision or value!=canonical:return None,'precision_loss'
    return {'calendar_or_datetime':canonical,'precision':precision,'approximate':False},None


def qualify_value(raw, quote, datatype, declared_unit=None, *, call_native=None):
    """Return raw-linked provisional qualification or a reason, never acceptance.

    The caller retains the statement occurrence, admitted definition and decision
    identity. No native retry, source mutation, graph write or semantic mapper.
    """
    result={'contract_version':1,'state':'unnormalized','datatype':datatype,
            'raw':raw,'quote':quote,'declared_unit':declared_unit}
    def reject(reason):return {**result,'reason':reason}
    if datatype not in ('number','date','text'):return reject('unsupported_datatype')
    if datatype=='text' and not isinstance(raw,str):return reject('not_text_literal')
    text=_raw_text(raw)
    occurrence=_literal_occurrence(text,quote) if text else None
    if occurrence is None:return reject('ungrounded_literal')
    if datatype=='date' and re.match(r'-\d|[T ]\d{2}:\d{2}',occurrence[1]):
        return reject('ungrounded_literal')
    if datatype=='number' and (re.search(r'\d[ \t\u00a0\u202f]+$',occurrence[0]) or re.match(r'[ \t\u00a0\u202f]+\d',occurrence[1])):
        return reject('ungrounded_literal')
    if datatype in ('number','date') and _UNCERTAINTY.search(occurrence[0]):return reject('unrepresented_uncertainty')
    if datatype in ('number','date') and re.match(r'\s*(?:±|[-−–—]|\bto\b|\bor\b|\bplus or minus\b|\+/-)\s*[-+]?\d|\s+or so\b',occurrence[1],re.I):
        return reject('unrepresented_uncertainty')
    if datatype=='number' and re.match(r'\s*[/⁄]',occurrence[1]):return reject('unrepresented_unit_context')
    # A bare numeric extraction omitting a written unit is not a complete
    # literal. Defer if its right context has an adjacent lexical unit rather
    # than asserting a dimensionless scalar.
    if datatype=='number' and re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?',text) and re.match(r'\s*[%$€£]|[ \t]+[^\W\d_]',occurrence[1]):
        return reject('unrepresented_unit_context')
    try:
        helper_unit=declared_unit
        if datatype=='number' and isinstance(declared_unit,str) and re.fullmatch(r'(thousand|million|billion|trillion)s? of .+',declared_unit,re.I):
            unit,scale=_declared(declared_unit)
            if unit is not None and scale is not None:
                helper_unit=unit+' '+next(k for k,v in _MAGNITUDES.items() if v==scale)
                result['native_declared_unit']=helper_unit
        output=(call_native or native)('normalize',{'raw':raw,'datatype':datatype,'declared_unit':helper_unit})
    except (RuntimeError,ValueError,OSError,TypeError):return reject('native_failure')
    if not isinstance(output,dict):return reject('invalid_native_result')
    result['native']=output
    if output.get('status')=='native_rejected':return reject('native_rejected')
    if output.get('status')!='native_provisional':return reject('invalid_native_result')
    provisional=output.get('value')
    if datatype=='number':value,reason=_guard_number(text,occurrence,declared_unit,provisional)
    elif datatype=='date':value,reason=_guard_date(text,provisional,output.get('temporal'))
    elif provisional==raw:value,reason={'text':raw},None
    else:value,reason=None,'precision_loss'
    if reason:return reject(reason)
    return {**result,'state':'qualified','value':value}


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def native_typed_shape(proposal):
    """Retain the actual upstream property metadata, never invent a type/unit."""
    datatype=proposal.get('datatype')
    if not proposal.get('value') or datatype is None:return None
    if datatype not in ('number','date','text','bool'):raise ValueError('invalid native typed property datatype')
    domains=proposal.get('domains',[]);ranges=proposal.get('ranges',[])
    if any(not isinstance(v,list) or not all(isinstance(k,str) and k for k in v) for v in (domains,ranges)):
        raise ValueError('invalid native typed property domain/range')
    return {'datatype':datatype,'declared_unit':None,'domains':list(domains),'ranges':list(ranges)}


def reviewed_typed_shape(definition, review):
    """A separate reviewer may select an explicit unit from the actual native definition.

    Utopia's proposal protocol has no unit field; preserve that limitation. A
    distinct typed unit is admitted only when the review names the exact unit
    already present in the proposed definition, not a guessed conversion.
    """
    shape=native_typed_shape(definition.get('native_proposal',{}))
    if shape is None:return None
    unit=review.get('declared_unit')
    if unit is not None:
        if (shape['datatype']!='number' or not isinstance(unit,str) or not unit.strip()
                or _declared(unit)[1] is None or not re.search(r'(?<![\w])'+re.escape(unit)+r'(?![\w])',definition['definition'],re.I)):
            raise ValueError('reviewed declared_unit is not explicit in native typed definition')
        shape['declared_unit']=unit
    return shape


def _view_basis(statement, row, definition):
    shape=definition.get('typed')
    if (not shape or definition.get('kind')!='attribute' or not definition.get('decision_id')
            or definition.get('origin') not in ('automatic','human')
            or row.get('status')!='resolved' or row.get('type_id')!=definition['id']
            or row.get('native_binding',{}).get('direction')!='forward'
            or row.get('native_binding',{}).get('key')!=definition['id']
            or row.get('native_binding',{}).get('id')!=row.get('index')
            or row.get('details',{}).get('native_binding')!=row.get('native_binding')
            or row.get('polarity')!='positive'
            or statement.get('object') is not None):
        raise ValueError('typed projection requires a resolved admitted native attribute')
    for name in statement:
        if _digest(row.get(name))!=_digest(statement.get(name)):
            raise ValueError('typed projection raw statement differs from binding')
    return {'contract_version':1,'statement_index':row['index'],
            'statement_digest':_digest(statement),'type_id':definition['id'],
            'type_decision_id':definition['decision_id'],'definition_digest':_digest(definition),
            'binding_digest':_digest(row['native_binding'])}


def _normalize_binding(statement,shape, *, call_native=None):
    args=(statement.get('value'),statement.get('quote'),shape['datatype'],shape['declared_unit'])
    # Class admission/alignment is a separate native seam; do not treat a
    # proposed class ID or raw lexical kind as proven class compatibility.
    if shape['domains'] or shape['ranges']:
        return {'contract_version':1,'state':'unnormalized','datatype':shape['datatype'],
                'raw':args[0],'quote':args[1],'declared_unit':args[3],
                'reason':'unproven_domain_or_range'}
    result=qualify_value(*args,call_native=call_native)
    qualifiers=statement.get('qualifiers') or []
    pairs=list(qualifiers.items()) if isinstance(qualifiers,dict) else qualifiers
    keys={pair[0].lower() for pair in pairs if isinstance(pair,(list,tuple)) and pair and isinstance(pair[0],str)}
    uncertain=keys & {'uncertainty','bound','range','precision','confidence'}
    approx=keys & {'approximate','approximation','estimate','estimated'}
    if result['state']=='qualified' and (uncertain or approx and not result['value'].get('approximate')):
        return {**{k:v for k,v in result.items() if k!='value'},'state':'unnormalized','reason':'unrepresented_statement_uncertainty'}
    return result


def typed_binding_view(statement,row,definition,native_sha256):
    from .extract_stage import ROOT
    binary=Path(os.environ.get('POC9_EXTRACT_BIN',str(ROOT/'extract/target/debug/poc9-extract')))
    basis=_view_basis(statement,row,definition)
    identity=hashlib.sha256(binary.read_bytes()).hexdigest()
    if native_sha256!=identity:raise ValueError('typed helper does not match native binding artifact')
    normalization=_normalize_binding(statement,definition['typed'])
    if hashlib.sha256(binary.read_bytes()).hexdigest()!=identity:raise ValueError('native artifact changed during typed helper call')
    return {**basis,'native_sha256':identity,'normalization':normalization,
            'normalization_trace_digest':_digest({'identity':identity,'binding':basis,'result':normalization})}


def validate_typed_binding(view,statement,row,definition,model_calls):
    if not isinstance(view,dict):raise ValueError('typed view object required')
    basis=_view_basis(statement,row,definition)
    if any(view.get(k)!=v for k,v in basis.items()) or not isinstance(view.get('native_sha256'),str) or not re.fullmatch(r'[0-9a-f]{64}',view['native_sha256']):
        raise ValueError('typed view evidence/admission identity mismatch')
    if not any(isinstance(t,dict) and t.get('native_sha256')==view['native_sha256'] and isinstance(t.get('request'),dict) and t['request'].get('operation')=='phrase' and isinstance(t.get('parsed'),dict) and row['native_binding'] in t['parsed'].get('choices',[]) for t in model_calls):
        raise ValueError('typed view lacks its actual retained native binding trace')
    saved=view.get('normalization')
    if not isinstance(saved,dict):raise ValueError('typed normalization object required')
    def retained_native(mode,payload):
        # Verify the exact retained provisional result, not a newer normalizer.
        if saved.get('reason')=='native_failure':raise RuntimeError('retained native failure')
        return saved.get('native')
    checked=_normalize_binding(statement,definition['typed'],call_native=retained_native)
    if _digest(saved)!=_digest(checked):raise ValueError('typed normalization differs from retained raw/native evidence')
    if view.get('normalization_trace_digest')!=_digest({'identity':view['native_sha256'],'binding':basis,'result':saved}):raise ValueError('typed normalization trace identity mismatch')
    if set(view)!=set(basis)|{'native_sha256','normalization','normalization_trace_digest'}:raise ValueError('unexpected typed view fields')
    return view

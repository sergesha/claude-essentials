"""Strict selected-publication normalized predicates and native GraphQL variables."""
from datetime import date,datetime,timezone
from decimal import Decimal
import re

_COMPARATORS=('eq','gt','ge','lt','le')
_SCOPE=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[a-z][a-z0-9_]*:[0-9a-f]{64}')
_UNITS=frozenset(('unitless','kg','m','people','USD','EUR','GBP','CNY','JPY','%'))


def _literal(value,kind,precision):
    if not isinstance(value,str) or not value or len(value)>500:raise ValueError('normalized bound requires a nonempty string')
    if kind=='number':
        if len(value)>128 or not re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?',value,re.ASCII):raise ValueError('number predicate requires a canonical decimal string')
        return value
    if kind=='calendar':
        pattern={'year':r'\d{4}','month':r'\d{4}-\d{2}','day':r'\d{4}-\d{2}-\d{2}'}[precision]
        if not re.fullmatch(pattern,value):raise ValueError('calendar bound must match selected precision')
        date.fromisoformat(value+{'year':'-01-01','month':'-01','day':''}[precision]);return value
    if kind=='instant':
        pattern={'hour':r'\d{4}-\d{2}-\d{2}T\d{2}','minute':r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}',
                 'second':r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}'}[precision]
        if not re.fullmatch(pattern+r'(?:Z|[+-]\d{2}:\d{2})',value) or value.endswith('-00:00'):
            raise ValueError('instant bound requires matching precision and explicit known timezone')
        if value[-6:-5] in ('+','-') and (int(value[-5:-3])>23 or int(value[-2:])>59):
            raise ValueError('invalid instant timezone offset')
        try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
        except (ValueError,OverflowError) as error:raise ValueError('invalid instant bound') from error
    return value


def validate_normalized_filter(spec):
    if not isinstance(spec,dict) or set(spec)-{'type_scope','kind','unit','scale_power','precision','uncertainty',*_COMPARATORS}:
        raise ValueError('invalid normalized_filter fields')
    spec={k:v for k,v in spec.items() if v is not None}
    scope=spec.get('type_scope');kind=spec.get('kind');precision=spec.get('precision')
    if not isinstance(scope,str) or not _SCOPE.fullmatch(scope):raise ValueError('exact package-scoped normalized type definition required')
    if kind not in ('number','calendar','instant','text'):raise ValueError('unknown normalized predicate kind')
    uncertainty=spec.get('uncertainty','exact')
    if uncertainty not in ('exact','approximate'):raise ValueError('unknown normalized uncertainty')
    if kind=='number':
        if not isinstance(spec.get('unit'),str) or spec['unit'] not in _UNITS or type(spec.get('scale_power')) is not int or spec['scale_power'] not in (0,3,6,9,12):
            raise ValueError('number predicate requires canonical unit and scale_power')
        if precision is not None and (not isinstance(precision,str) or not re.fullmatch(r'(?:0|3|6|9|12):\d{1,3}',precision)):
            raise ValueError('invalid numeric source precision')
    else:
        if 'unit' in spec or 'scale_power' in spec:raise ValueError('unit and scale are only for numbers')
        if kind=='calendar' and precision not in ('year','month','day'):raise ValueError('calendar precision required')
        if kind=='instant' and precision not in ('hour','minute','second'):raise ValueError('instant precision required')
        if kind=='text' and precision is not None:raise ValueError('text has no numeric/temporal precision')
    bounds=[k for k in _COMPARATORS if k in spec]
    if not bounds or ('eq' in bounds and len(bounds)>1) or ('gt' in bounds and 'ge' in bounds) or ('lt' in bounds and 'le' in bounds) or (kind=='text' and bounds!=['eq']):
        raise ValueError('normalized_filter requires equality or compatible lower/upper bound(s)')
    for k in bounds:spec[k]=_literal(spec[k],kind,precision)
    spec['uncertainty']=uncertainty
    return spec


def _field(kind):return {'number':'normalized_number','calendar':'normalized_date_text','instant':'normalized_instant','text':'normalized_text'}[kind]


def _constraints(spec):
    result={'status':'accepted','normalized_type_scope':spec['type_scope'],
            'normalized_datatype':('date' if spec['kind'] in ('calendar','instant') else spec['kind']),
            'normalized_uncertainty':spec['uncertainty']}
    if spec['kind']=='number':result.update(normalized_unit=spec['unit'],normalized_scale=str(spec['scale_power']))
    if 'precision' in spec:result['normalized_precision']=spec['precision']
    return result


def normalized_matches(record,spec):
    if any(record.get(k)!=v for k,v in _constraints(spec).items()):return False
    field=_field(spec['kind']);value=record.get(field)
    if value is None:return False
    def comparable(v):
        if spec['kind']=='number':return Decimal(str(v))
        if spec['kind']=='instant':return datetime.fromisoformat(v.replace('Z','+00:00'))
        return v
    left=comparable(value)
    for op in _COMPARATORS:
        if op not in spec:continue
        right=comparable(spec[op]);compare={'eq':lambda:left==right,'gt':lambda:left>right,'ge':lambda:left>=right,'lt':lambda:left<right,'le':lambda:left<=right}
        if not compare[op]():return False
    return True


def native_normalized_query(spec):
    """All fields/operators are static; caller values are GraphQL variables."""
    variables={};declarations=[];conditions=[]
    def bind(value,scalar):
        name='v'+str(len(variables));variables[name]=value;declarations.append(f'${name}:{scalar}!');return '$'+name
    for field,value in _constraints(spec).items():conditions.append(field+':{eq:'+bind(value,'String')+'}')
    scalar={'number':'BigFloat','calendar':'String','instant':'DateTime','text':'String'}[spec['kind']]
    ops=[k+':'+bind(spec[k],scalar) for k in _COMPARATORS if k in spec]
    conditions.append(_field(spec['kind'])+':{'+','.join(ops)+'}')
    return {'query':'query('+','.join(declarations)+'){Record(filter:{'+','.join(conditions)+'}){key}}','variables':variables}

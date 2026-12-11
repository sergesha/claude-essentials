"""Guard native Utopia results rather than accepting a permissive scalar."""
import os
import pytest
from knowledge_atlas.core.typed_values import qualify_value

pytestmark=pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit native Utopia binary required')


@pytest.mark.parametrize('raw,quote,unit,want,reason',[
    ('$5 billion','Revenue was $5 billion (USD).','USD million','5000',None),
    ('$5 billion (USD)','Revenue was $5 billion (USD).','billions of US dollars','5',None),
    ('$5 billion','Revenue was $5 billion.','USD million',None,'ambiguous_currency'),
    ('€30 million','Revenue was €30 million.','USD million',None,'native_rejected'),
    ('5 kg','Length reported as 5 kg.','meter',None,'incompatible_unit'),
    ('5 bananas','Length reported as 5 bananas.','meter',None,'unknown_unit'),
    ('1,250 employees','There are 1,250 employees.','thousand people','1.25',None),
    ('About 350 people','About 350 people were present.','people','350',None),
    ('42% from customers in Europe','42% from customers in Europe.',None,None,'unsupported_literal'),
    ('5000','Revenue 5000.','USD million',None,'missing_unit'),
    ('9007199254740993','ID count 9007199254740993.',None,None,'precision_loss'),
    (9007199254740993,'ID count 9007199254740993.',None,None,'precision_loss'),
    ('0.12345678901234567890123456789','Measurement 0.12345678901234567890123456789.',None,None,'precision_loss'),
    ('5 kg','Mass 5 kg.','kg','5',None),
    ('125.25','Reported 125.25.',None,'125.25',None),
    ('not measured','Mass not measured.',None,None,'native_rejected'),
    ('5','Measured 15.',None,None,'ungrounded_literal'),
    ('5','At least 5 units checked.',None,None,'unrepresented_uncertainty'),
    ('5','Measured 5 to 7 kg.',None,None,'unrepresented_uncertainty'),
    ('5','Measured 5 kg.',None,None,'unrepresented_unit_context'),
    ('5 kg','Mass −5 kg.','kg',None,'ungrounded_literal'),
    ('250','Count 1 250.',None,None,'ungrounded_literal'),
    ('1','Count 1 250.',None,None,'ungrounded_literal'),
    ('1','Rate 1/2.',None,None,'ungrounded_literal'),
    ('5 kg','Range 5 kg - 7 kg.','kg',None,'unrepresented_uncertainty'),
    ('5 kg','Rate 5 kg/day.','kg',None,'unrepresented_unit_context'),
    ('5 kg','Around 5 kg.','kg',None,'unrepresented_uncertainty'),
    ('5 kg','Estimated at 5 kg.','kg',None,'unrepresented_uncertainty'),
    ('5 kg','Mass 5 kg or so.','kg',None,'unrepresented_uncertainty'),
    ('$5 billion','USD $5 billion CAD.','USD million',None,'incompatible_unit'),
    ('€5 million','€5 million (USD).','EUR million',None,'incompatible_unit'),
    ('$5 billion','Amounts in CAD and USD; revenue $5 billion.','USD million',None,'ambiguous_currency'),
])
def test_native_number_value(raw,quote,unit,want,reason):
    view=qualify_value(raw,quote,'number',unit)
    assert view['raw']==raw and view['quote']==quote
    if want is None:
        assert view['state']=='unnormalized' and view['reason']==reason
        assert 'value' not in view
    else:
        assert view['state']=='qualified' and view['value']['decimal']==want
        assert view['value']['approximate']==str(raw).startswith('About')
        assert view['native']['status']=='native_provisional'


@pytest.mark.parametrize('raw,expected,precision,reason',[
    ('Sept. 2020','2020-09','month',None),
    ('2020-02-30',None,None,'native_rejected'),
    ('05/06/2020',None,None,'native_rejected'),
    ('2025-09-30 14:32',None,None,'unknown_timezone'),
    ('2025-09-30T14:32:21+02:00','2025-09-30T14:32:21+02:00','second',None),
    ('2025-09-30','2025-09-30','day',None),
    ('2025-09-30T14:32:21-00:00',None,None,'unknown_timezone'),
])
def test_native_temporal_qualification(raw,expected,precision,reason):
    view=qualify_value(raw,'Recorded '+raw+'.','date')
    assert view['raw']==raw
    if expected is None:
        assert view['state']=='unnormalized' and view['reason']==reason
    else:
        assert view['state']=='qualified'
        assert view['value']['calendar_or_datetime']==expected and view['value']['precision']==precision
        if precision=='second': assert view['value']['utc']=='2025-09-30T12:32:21+00:00'
        else: assert 'utc' not in view['value']


def test_native_text_preserves_literal_not_entity_guess():
    assert qualify_value(1234,'Book 1234.','text')['reason']=='not_text_literal'
    assert qualify_value('Northwind','Name Northwind.','text')['value']['text']=='Northwind'
    assert qualify_value(' A ','Value: A.','text')['reason']=='ungrounded_literal'
    # Native truncation is not faithful text.
    long='x'*501
    assert qualify_value(long,long,'text')['reason']=='precision_loss'


def test_calendar_precision_not_a_prefix_of_more_precise_source():
    assert qualify_value('2020','Recorded 2020-09.','date')['reason']=='ungrounded_literal'
    assert qualify_value('2020-09','Recorded 2020-09-30.','date')['reason']=='ungrounded_literal'

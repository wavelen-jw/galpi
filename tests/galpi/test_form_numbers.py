"""Calculations with an existing printed label stay subject to exact checks."""
from galpi.onedit.form_skill import checked_number

def test_calculated_in_printed_gaps():
    assert checked_number('1400*3','합계 4,200원','합계       원')
    assert checked_number('1400*3','금 4,200원정(￦ 4200)','금    원정(￦    )')
    assert checked_number('1 / 4','총 0.25 kg','총    kg')
    assert checked_number('1-2','차이 -1개','차이    개')
    assert checked_number('1400*3','4,200')

def test_labelled_values_do_not_relax_checks():
    for text in ['금 4200원정(￦ 4201)','금 4200원정(￦  )','금 4200원정(￦ 4200) 후 지급',
                 '금 4200원정(￦ -4200)','금 4,200원(￦ 4200)','금 4200원정(￥ 4200)',
                 '금 4,20,0원정(￦ 4200)','금 4200원정(￦ 4200.1)','금 4200원정(￦ 4200)2']:
        assert not checked_number('1400*3',text,'금    원정(￦    )')
    for source in ['','4200','금  원','금    만원','제2항 금    원','합계 원','합계\t원']:
        assert not checked_number('1400*3','합계 4200원',source)
    assert not checked_number('4200/0','총 4200원','총    원')
    assert not checked_number('4100','총 4200원','총    원')

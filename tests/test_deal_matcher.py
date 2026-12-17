"""Tolkningen av Claudes svar i AI-matchningen.

2026-12-17 föll en hel omgång med "Extra data" eftersom svaret hade mer än en
lista, och veckan fick 110 matchningar i stället för 132. Inga anrop till Claude.
"""
from app.deal_matcher import _parse_matches

A = {"ingredient": "kyckling", "deal_nr": 3}
B = {"ingredient": "grädde", "deal_nr": 7}


def test_one_plain_list():
    assert _parse_matches('[{"ingredient": "kyckling", "deal_nr": 3}]') == [A]


def test_code_fence_and_text_around():
    svar = 'Här är matchningarna:\n```json\n[{"ingredient": "kyckling", "deal_nr": 3}]\n```\nKlart.'
    assert _parse_matches(svar) == [A]


def test_two_lists_are_both_read():
    svar = (
        '[{"ingredient": "kyckling", "deal_nr": 3}]\n\n'
        'Fler matchningar:\n[{"ingredient": "grädde", "deal_nr": 7}]'
    )
    assert _parse_matches(svar) == [A, B]


def test_bracket_in_text_before_the_list_is_skipped():
    svar = 'Notera [obs]: vissa saknas.\n[{"ingredient": "grädde", "deal_nr": 7}]'
    assert _parse_matches(svar) == [B]


def test_broken_list_does_not_drop_a_good_one():
    svar = '[{"ingredient": "kyckling", "deal_nr": }]\n[{"ingredient": "grädde", "deal_nr": 7}]'
    assert _parse_matches(svar) == [B]


def test_non_objects_are_ignored():
    assert _parse_matches('[1, "text", {"ingredient": "kyckling", "deal_nr": 3}]') == [A]


def test_empty_and_unreadable_answers_give_nothing():
    assert _parse_matches("") == []
    assert _parse_matches("[]") == []
    assert _parse_matches("Inga matchningar hittades.") == []

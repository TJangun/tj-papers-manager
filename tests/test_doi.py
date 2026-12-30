"""DOI normalisation must not swallow arXiv identifiers or vice versa."""
from core.doi import is_doi, normalize_doi


def test_normalizes_a_bare_doi():
    assert normalize_doi('10.1145/3219819.3220007') == '10.1145/3219819.3220007'


def test_strips_doi_org_and_dx_doi_urls():
    assert normalize_doi('https://doi.org/10.1145/3219819.3220007') == \
        '10.1145/3219819.3220007'
    assert normalize_doi('http://dx.doi.org/10.1145/3219819.3220007') == \
        '10.1145/3219819.3220007'
    assert normalize_doi('https://www.doi.org/10.1145/3219819.3220007') == \
        '10.1145/3219819.3220007'


def test_strips_the_doi_prefix_case_insensitively():
    assert normalize_doi('doi:10.1145/3219819.3220007') == '10.1145/3219819.3220007'
    assert normalize_doi('DOI: 10.1145/3219819.3220007') == '10.1145/3219819.3220007'


def test_strips_surrounding_whitespace_trailing_slash_and_punctuation():
    assert normalize_doi('  10.1145/3219819.3220007  ') == '10.1145/3219819.3220007'
    assert normalize_doi('10.1145/3219819.3220007/') == '10.1145/3219819.3220007'
    assert normalize_doi('10.1145/3219819.3220007.') == '10.1145/3219819.3220007'
    assert normalize_doi('(10.1145/3219819.3220007)') == '10.1145/3219819.3220007'
    assert normalize_doi('(doi:10.1145/3219819.3220007).') == '10.1145/3219819.3220007'


def test_preserves_the_case_used_by_the_registrant():
    assert normalize_doi('10.1145/ABCdef.123') == '10.1145/ABCdef.123'


def test_rejects_arxiv_identifiers():
    # A legacy arXiv ID contains a slash, which the library page used to treat
    # as a DOI, so this is the regression that matters most.
    assert normalize_doi('hep-th/9901001') == ''
    assert normalize_doi('2301.12345') == ''
    assert normalize_doi('math.GT/0309136') == ''
    assert normalize_doi('https://arxiv.org/abs/1706.06978') == ''


def test_rejects_other_non_dois():
    assert normalize_doi('') == ''
    assert normalize_doi(None) == ''
    assert normalize_doi('not-a-doi') == ''
    assert normalize_doi('10.1145') == ''          # no registrant suffix
    assert normalize_doi('https://example.com/10.1145/123') == ''


def test_is_doi_agrees_with_normalize():
    assert is_doi('doi:10.1145/3219819.3220007') is True
    assert is_doi('hep-th/9901001') is False
    assert is_doi('') is False

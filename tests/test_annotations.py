"""pdf_annotations CRUD tests."""
import core.db
from core.db import (
    Paper, PdfAnnotation,
    get_annotations, add_annotation, delete_annotation,
)


def _create_paper():
    paper = core.db.add_paper(title='Test Paper', arxiv_id='2301.12345')
    return paper.id


def test_add_and_retrieve_annotation():
    paper_id = _create_paper()

    ann = add_annotation(paper_id, 1, [10, 20, 200, 30], type='highlight', color='#ffff00')
    assert ann['id'] is not None
    assert ann['rect'] == [10, 20, 200, 30]
    assert ann['type'] == 'highlight'
    assert ann['color'] == '#ffff00'

    result = get_annotations(paper_id)
    assert len(result) == 1
    assert result[0]['id'] == ann['id']


def test_filter_annotations_by_page():
    paper_id = _create_paper()
    add_annotation(paper_id, 1, [0, 0, 100, 20])
    add_annotation(paper_id, 1, [0, 30, 100, 50])
    add_annotation(paper_id, 3, [0, 0, 200, 20])

    assert len(get_annotations(paper_id)) == 3
    assert len(get_annotations(paper_id, page_number=1)) == 2
    assert len(get_annotations(paper_id, page_number=3)) == 1
    assert len(get_annotations(paper_id, page_number=99)) == 0


def test_delete_annotation():
    paper_id = _create_paper()
    ann = add_annotation(paper_id, 1, [10, 20, 200, 30])
    ann_id = ann['id']

    assert delete_annotation(ann_id) is True
    assert delete_annotation(ann_id) is False  # already gone
    assert get_annotations(paper_id) == []


def test_cascade_deletes_annotations_when_paper_is_deleted():
    paper_id = _create_paper()
    ann_id = add_annotation(paper_id, 1, [0, 0, 100, 30])['id']

    core.db.delete_paper(paper_id)

    with core.db.Session() as s:
        assert s.query(PdfAnnotation).get(ann_id) is None

import numpy as np
import pytest

from app.review_agent.edit_plan import components, validate_plan, execute_plan, decode_region, encode
from app.review_agent import vision


def specimen():
    old = np.zeros((24, 30), bool)
    old[7:17, 7:17] = True
    old[8:12, 23:27] = True
    context = dict(box=[2, 2, 29, 22], label_value=1, intent="remove", slice_context={})
    images = dict(image=np.ones(old.shape)*100, labels=old.astype(np.uint8), target_mask=old,
                  protected_mask=np.zeros_like(old), label_coverage=np.ones_like(old), spacing=[1, 1], neighbors=[])
    return context, images


def plan(operation, **changes):
    return dict(operation=operation, bbox=[2, 2, 29, 22], component_ids=[], region_ids=[],
                radius_px=None, direction="all", reason="synthetic explicit edit") | changes


def run(raw, action, context, images, regions=()):
    _, catalog = components(images['target_mask'], context['box'])
    validated = validate_plan(raw, action, context['box'], images['image'].shape, catalog, regions)
    result = execute_plan(validated, action, context, images, regions)
    after = images['target_mask'].copy()
    for region in result['regions']:
        after |= decode_region(region, 'add_mask', after.shape)
        after &= ~decode_region(region, 'remove_mask', after.shape)
    return after, result


@pytest.mark.parametrize('direction,erased', [('right',(slice(7,17),slice(15,17))),
    ('left',(slice(7,17),slice(7,9))), ('top',(slice(7,9),slice(7,17))), ('bottom',(slice(15,17),slice(7,17)))])
def test_directional_shrink_exact_pixels_keeps_neighbor(direction, erased):
    ctx, images = specimen()
    expected = images['target_mask'].copy()
    expected[erased] = False
    after, result = run(plan('shrink', component_ids=['C1'], radius_px=2, direction=direction), 'remove', ctx, images)
    np.testing.assert_array_equal(after, expected)
    assert result['execution']['removed_pixels'] == 20
    assert result['execution']['added_pixels'] == 0
    assert images['target_mask'].sum() == 116  # Input draft remains immutable.


def test_expansion_respects_selected_component_box_and_protection():
    ctx, images = specimen()
    images['protected_mask'][8,17] = True
    raw = plan('expand', bbox=[5,5,19,19], component_ids=['C1'], radius_px=3, direction='right')
    after, result = run(raw, 'widen', ctx, images)
    expected = images['target_mask'].copy()
    expected[7:17,17:19] = True
    expected[8,17] = False
    np.testing.assert_array_equal(after, expected)
    assert result['execution']['removed_pixels'] == 0
    assert result['execution']['blocked_pixels'] == 1


def test_component_delete_selects_only_named_object_without_graph_cut(monkeypatch):
    import app.review_agent
    monkeypatch.setattr(app.review_agent, 'propose', lambda *a, **k: pytest.fail('Unexpected graph cut'))
    ctx, images = specimen()
    after, result = run(plan('delete_component', component_ids=['C2']), 'remove_component', ctx, images)
    assert after.sum() == 100 and after[7:17,7:17].all()
    assert not after[8:12,23:27].any()
    assert result['execution']['removed_pixels'] == 16


def test_component_delete_is_all_or_nothing():
    ctx, images = specimen()
    images['protected_mask'][8,23] = True
    with pytest.raises(ValueError, match='完整删除'):
        run(plan('delete_component', component_ids=['C2']), 'remove_component', ctx, images)
    with pytest.raises(ValueError, match='延伸'):
        run(plan('delete_component', bbox=[24,8,28,13], component_ids=['C2']), 'remove_component', ctx, images)


def test_apply_existing_candidate_is_exact_not_recomputed():
    ctx, images = specimen()
    patch = np.array([[1,0],[0,1]], dtype=bool)
    region = dict(region_id='r1', bbox=[8,8,10,10], action='remove', reason='selected',
                  add_mask=encode(np.zeros_like(patch)),remove_mask=encode(patch))
    after, result = run(plan('apply_regions', region_ids=['r1']), 'remove', ctx, images, [region])
    expected = images['target_mask'].copy()
    expected[8,8] = expected[9,9] = False
    np.testing.assert_array_equal(after, expected)
    assert result['execution']['removed_pixels'] == 2


@pytest.mark.parametrize('raw,action', [
    (None,'remove'), (plan('delete_component'),'remove_component'),
    (plan('delete_component',component_ids=['C99']),'remove_component'),
    (plan('shrink',radius_px=1),'add'), (plan('shrink',radius_px=4),'remove'),
    (plan('shrink',radius_px=True),'remove'), (plan('shrink',radius_px=1,bbox=[0,0,29,22]),'remove'),
    (plan('shrink',radius_px=1,bbox=[2.0,2,29,22]),'remove'), (plan('paint',radius_px=1),'remove'),
    (plan('shrink',radius_px=1,invented_parameter=True),'remove'), (plan('refine'),'none'),
    (plan('refine'),'remove'),
    (plan('apply_regions',region_ids=['unknown']),'remove')])
def test_invalid_or_ambiguous_plans_are_not_reinterpreted(raw, action):
    ctx, images = specimen()
    with pytest.raises(ValueError):
        run(raw, action, ctx, images)


def test_no_box_no_implicit_full_image_edit():
    ctx, images = specimen()
    ctx['box'] = None
    with pytest.raises(ValueError, match='先框选'):
        validate_plan(plan('refine'), 'remove', None, images['image'].shape, [], [])


def test_zero_change_is_reported_without_fallback():
    ctx, images = specimen()
    after, result = run(plan('shrink', bbox=[2,2,5,5], radius_px=1), 'remove', ctx, images)
    np.testing.assert_array_equal(after, images['target_mask'])
    assert result['execution']['status'] == 'no_change'


def test_model_reply_survives_missing_plan_but_cannot_trigger_edit(monkeypatch):
    ctx, images = specimen()
    monkeypatch.setattr(vision.secrets, 'randbelow', lambda _:1234)
    monkeypatch.setattr(vision,'_completion',lambda *a: ({'view_check':'2234','reply':'只擦除右侧一层。','action':'remove'},'test'))
    response = vision.ask_about_slice('请擦除右侧一层', {}, images['image'],images['target_mask'],
                                      ctx['box'],[],[],config=('unused','test',''))
    assert response['reply'] == '只擦除右侧一层。'
    assert response['edit_plan'] is None and response['execution']['status']=='needs_clarification'


def test_model_polygon_removes_exact_pixels_independent_of_gray_values(monkeypatch):
    from app import review_agent
    monkeypatch.setattr(review_agent, 'propose', lambda *a, **k: pytest.fail('Must not run local segmentation'))
    ctx, images = specimen()
    outline = [[8,8],[11,8],[11,10],[8,10]]
    raw = plan('paint', remove_polygons=[outline])
    expected = images['target_mask'].copy()
    expected[8:11,8:12] = False
    for pixels in (np.zeros_like(images['image']),np.random.default_rng(42).normal(size=images['image'].shape)):
        after,result = run(raw,'remove',ctx,images|{'image':pixels})
        np.testing.assert_array_equal(after, expected)
        assert result['execution']['removed_pixels']==12
        assert result['execution']['image_segmentation_used'] is False


def test_model_polygon_adds_only_explicit_outline_and_protects_other_labels():
    ctx,images = specimen()
    images['protected_mask'][3,3] = True
    raw = plan('paint',add_polygons=[[[2,2],[5,2],[5,5],[2,5]]])
    after,result = run(raw,'add',ctx,images)
    expected = images['target_mask'].copy()
    expected[2:6,2:6] = True
    expected[3,3] = False
    np.testing.assert_array_equal(after,expected)
    assert result['execution']['added_pixels']==15 and result['execution']['blocked_pixels']==1


@pytest.mark.parametrize('polygon',[
    [[7,7],[10,10],[7,10],[10,7]],  # crossed
    [[7,7],[8,8],[9,9]],  # zero area
    [[1,1],[5,1],[5,5]],  # outside the expert's box
    [[7,7],[9,7],[9,9],[7,7]],  # repeated endpoint
    [[7,7],[9,7]],
    [[7,7],[9.5,7],[9,9]],
])
def test_invalid_model_outlines_are_rejected_without_repair(polygon):
    ctx,images = specimen()
    with pytest.raises(ValueError):
        run(plan('paint',remove_polygons=[polygon]),'remove',ctx,images)


def test_model_cannot_add_and_remove_same_polygon():
    ctx,images = specimen()
    p = [[7,7],[9,7],[9,9],[7,9]]
    with pytest.raises(ValueError,match='同时'):
        run(plan('paint',add_polygons=[p],remove_polygons=[p]),'reshape',ctx,images)


def test_polygon_can_explicitly_limit_removal_to_named_component():
    ctx,images = specimen()
    raw = plan('paint',component_ids=['C1'],remove_polygons=[[[2,2],[28,2],[28,21],[2,21]]])
    after,result = run(raw,'remove',ctx,images)
    assert not after[7:17,7:17].any() and after[8:12,23:27].all()
    assert result['execution']['removed_pixels']==100

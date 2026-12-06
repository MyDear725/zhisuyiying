"""Binary 4-neighbour s/t min-cut on a native displayed plane and its fixed halo."""
from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order, maximum_flow


# Fixed engineering defaults in physical space; these have not been clinically calibrated.
BAND_MM = 5.0
SCALE = 256
CHANGE_COST = 0.72
HARD = 1_000_000  # exceeds any one vertex's four incident and bounded unary costs


@dataclass
class Energy:
    background: np.ndarray
    foreground: np.ndarray
    horizontal: np.ndarray
    vertical: np.ndarray
    add_prior: np.ndarray
    remove_prior: np.ndarray
    original: np.ndarray

    def delta(self, selected, candidate):
        # Incremental cost of accepting this component alone. Include crossing edges.
        y, x = np.where(selected)
        a, b = max(0, y.min()-1), min(self.original.shape[0], y.max()+2)
        l, r = max(0, x.min()-1), min(self.original.shape[1], x.max()+2)
        area = np.s_[a:b, l:r]
        old = self.original[area]
        new = np.where(selected[area], candidate[area], old)
        direction = new.astype(float) - old
        appearance = np.sum(direction * (self.foreground[area] - self.background[area]))
        change = np.count_nonzero(direction) * CHANGE_COST
        prior = np.sum(direction * (self.add_prior[area] - self.remove_prior[area]))
        h = self.horizontal[a:b,l:r-1]
        v = self.vertical[a:b-1,l:r]
        edge = (np.sum(h * ((new[:,1:] != new[:,:-1]).astype(float) - (old[:,1:] != old[:,:-1])))
                + np.sum(v * ((new[1:] != new[:-1]).astype(float) - (old[1:] != old[:-1]))))
        return {k: round(float(value), 4) for k, value in (
            ("appearance", appearance), ("boundary", edge), ("change",change),
            ("prior",prior), ("total",appearance + edge + change + prior))}


def _cut(energy, edit_fg, edit_bg, foreground_seeds, background_seeds, prior):
    old = energy.original
    height, width = old.shape
    count = old.size
    ids = np.arange(count, dtype=np.int32).reshape(old.shape)
    source, sink = count, count+1
    bg = energy.background + CHANGE_COST * old
    fg = energy.foreground + CHANGE_COST * ~old
    if prior:
        fg = fg + energy.add_prior
        bg = bg + energy.remove_prior
    bg = np.where((old & ~edit_bg) | foreground_seeds, HARD, bg)
    fg = np.where((~old & ~edit_fg) | background_seeds, HARD, fg)
    # Source side is foreground, therefore a source->node cut pays the BG cost.
    u = np.concatenate((np.full(count, source), ids.ravel(), ids[:,:-1].ravel(),
                        ids[:,1:].ravel(), ids[:-1].ravel(), ids[1:].ravel()))
    v = np.concatenate((ids.ravel(), np.full(count, sink), ids[:,1:].ravel(),
                        ids[:,:-1].ravel(), ids[1:].ravel(), ids[:-1].ravel()))
    weights = np.concatenate((bg.ravel(), fg.ravel(), energy.horizontal.ravel(),
                             energy.horizontal.ravel(),energy.vertical.ravel(),energy.vertical.ravel()))
    graph = coo_matrix((np.rint(weights*SCALE).astype(np.int32),(u,v)),
                       shape=(count+2,count+2)).tocsr()
    graph.eliminate_zeros()
    flow = maximum_flow(graph, source, sink)
    residual = graph - flow.flow
    residual.eliminate_zeros()
    reachable = breadth_first_order(residual, source, directed=True, return_predecessors=False)
    selection = np.zeros(count+2, dtype=bool)
    selection[reachable] = True
    return selection[:count].reshape((height,width))


def solve_roi(image, mask, intent, task_priors, seeds, spacing):
    """Solve with and without soft priors on identical data, domains and hard constraints.

    All arrays use (row, column). Seeds supply editable, protected, valid, optional
    foreground/background and directional local hints. The caller supplies a halo.
    """
    image = np.asarray(image,dtype=np.float64)
    old = np.asarray(mask,dtype=bool)
    zeros = np.zeros(old.shape, bool)
    valid = np.isfinite(image) & seeds.get("valid", True)
    editable = seeds["editable"] & valid
    protected = seeds.get("protected",zeros)
    locked = seeds.get("locked",zeros)
    fg_seed = seeds.get("foreground",zeros) & editable & ~protected & ~locked
    bg_seed = seeds.get("background",zeros) & editable & ~protected & ~locked
    if np.any(fg_seed & bg_seed):
        raise ValueError("相互矛盾的前景和背景种子")
    old_distance = ndi.distance_transform_edt(old, sampling=spacing) if old.any() else np.zeros(old.shape)
    outer_distance = (ndi.distance_transform_edt(~old, sampling=spacing)
                      if old.any() else np.full(old.shape,np.inf))
    sampled = valid & seeds.get('label_coverage', True)
    fg_stable = old & sampled & ~protected & (old_distance >= min(2.0, np.max(old_distance)))
    bg_stable = ~old & sampled & ~protected & (outer_distance >= 3.0)
    fg_values = image[fg_seed] if fg_seed.sum() >= 3 else image[fg_stable]
    fg_source = 'current_draft'
    bg_source = 'current_draft'
    if fg_values.size < 3:
        fg_values = np.asarray(seeds.get("neighbor_fg_samples", []))
        fg_source = 'adjacent_saved_draft'
    bg_values = image[bg_seed] if bg_seed.sum() >= 3 else image[bg_stable]
    if bg_values.size < 3:
        bg_values = np.asarray(seeds.get('neighbor_bg_samples', []))
        bg_source = 'adjacent_saved_draft'
    if fg_values.size < 3 or bg_values.size < 3:
        return {"reason":"当前框附近缺少足够的目标或背景外观样本。"}
    centers = np.array([np.median(bg_values), np.median(fg_values)])
    variability = np.array([np.median(np.abs(values-center))
                            for values, center in zip((bg_values,fg_values), centers)])*1.4826
    contrast = abs(centers[1] - centers[0])
    if contrast <= max(1e-6, 0.65*max(variability)):
        return {"reason":"目标与背景的局部强度重叠，无法可靠定位这次修改。"}
    widths = np.maximum(variability, contrast*0.36)
    # Costs are bounded so noisy pixels that fit neither tissue do not dictate edits.
    clean = np.where(valid, image, centers[0])
    background, foreground = [np.minimum(6.0, np.abs((clean-center)/scale)**1.6)
                              for center, scale in zip(centers,widths)]
    edge_scale = max(contrast*0.42, max(variability), 1e-6)
    def weights(gradient, axis_spacing):
        return 1.25 * np.clip(min(spacing)/axis_spacing,0.1,1) * (
            0.04 + np.exp(-0.5*(gradient/edge_scale)**2))
    energy = Energy(background,foreground,weights(np.diff(clean,axis=1),spacing[1]),
                    weights(np.diff(clean,axis=0),spacing[0]),
                    task_priors["foreground_cost"],task_priors["background_cost"],old)
    domain = editable & ~locked
    allowed_add = domain & ~old & (intent in ("reshape","add")) & seeds.get("add_hint",True)
    allowed_remove = domain & old & (intent in ("reshape","remove")) & seeds.get("remove_hint",True)
    if intent == "reshape":
        allowed_add &= outer_distance <= BAND_MM
        allowed_remove &= old_distance <= BAND_MM
    fg_seed &= allowed_add | old
    bg_seed &= allowed_remove | ~old
    def solve(use_prior):
        proposed = _cut(energy, allowed_add & ~protected, allowed_remove & ~protected,
                        fg_seed, bg_seed, use_prior)
        # Avoid snapping to an unrelated same-intensity object across a background gap.
        if old.any() or fg_seed.any():
            attached = ndi.binary_propagation(old | fg_seed, mask=proposed | old)
            proposed &= attached
        return proposed
    without = solve(False)
    with_prior = solve(True) if task_priors["active"] else without.copy()
    candidate = with_prior if task_priors.get("enabled",True) else without
    # A conflict is an uneditable non-target pixel favoured by current appearance
    # next to the target, explicitly distinct from a proposed change.
    blocked = allowed_add & protected & (foreground + CHANGE_COST < background)
    conflict = ndi.binary_propagation(blocked & ndi.binary_dilation(old | candidate), mask=blocked)
    if not task_priors.get("enabled",True):
        energy.add_prior = np.zeros_like(foreground)
        energy.remove_prior = np.zeros_like(background)
    return dict(candidate=candidate, with_prior=with_prior, without_prior=without,
                energy=energy, conflict=conflict,
                foreground_median=float(centers[1]),background_median=float(centers[0]),
                foreground_samples=int(fg_values.size),background_samples=int(bg_values.size),
                foreground_source=fg_source,background_source=bg_source)

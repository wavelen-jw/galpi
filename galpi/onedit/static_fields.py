"""Reduce supported HWPX fields to their visible runs without evaluating them."""

import re

from fastapi import HTTPException
import lxml.etree as etree

from .policy import check

_STATIC = frozenset(("HYPERLINK", "BOOKMARK", "FORMULA", "CROSSREF"))
_SHAPE = "editor_shared_form_shape"
_NUMBER = re.compile(r"[0-9]{1,10}")


def _name(node):
    return etree.QName(node).localname if node is not None and isinstance(node.tag, str) else ""


def _wrapper(field):
    ctrl = field.getparent()
    check(_name(ctrl) == "ctrl" and len(ctrl) == 1 and not (ctrl.text or "").strip()
          and not (ctrl.tail or "").strip() and not (field.tail or "").strip()
          and not (field.text or "").strip(), _SHAPE, 422)
    run = ctrl.getparent()
    check(_name(run) == "run" and _name(run.getparent()) == "p", _SHAPE, 422)
    return ctrl


def _pairs(root):
    """Validate before detaching either marker. Never discard an embedded paragraph."""
    seen = set()
    active = None
    for field in root.iter("{*}fieldBegin", "{*}fieldEnd"):
        ctrl = _wrapper(field)
        if _name(field) == "fieldBegin":
            key, kind = field.get("id", ""), field.get("type")
            check(active is None and _NUMBER.fullmatch(key) and key not in seen
                  and (kind in _STATIC or kind == "CLICK_HERE"), _SHAPE, 422)
            seen.add(key)
            if kind in _STATIC:
                for child in field:
                    check(not (child.tail or "").strip(), _SHAPE, 422)
                    if _name(child) == "metaTag":
                        check(not len(child), _SHAPE, 422)
                        continue
                    check(_name(child) == "parameters" and not (child.text or "").strip(), _SHAPE, 422)
                    for value in child:
                        check(_name(value) in ("stringParam", "integerParam", "booleanParam")
                              and not len(value) and not (value.tail or "").strip(), _SHAPE, 422)
            active = ctrl
        else:
            if active is None:
                raise HTTPException(422, _SHAPE)
            check(not len(field)
                  and field.get("beginIDRef") == active[0].get("id")
                  and field.get("fieldid") == active[0].get("fieldid"), _SHAPE, 422)
            if active[0].get("type") in _STATIC:
                # A field extending outside the paragraph cannot safely be
                # changed by a mapping that owns only one of the two markers.
                check(active.getparent().getparent() is ctrl.getparent().getparent(), _SHAPE, 422)
                yield active, ctrl
            active = None
    check(active is None, _SHAPE, 422)


def controls(root):
    """Permit only validated static fields to become new private input positions."""
    try:
        return {ctrl for pair in _pairs(root) for ctrl in pair}
    except HTTPException:
        # Keep existing private mapping available in unrelated paragraphs.
        return set()


def clear_paragraph(p):
    """Detach field controls on a validated position being overwritten privately."""
    wrappers = p.findall("{*}run/{*}ctrl")
    ids = {ctrl[0].get("id") for ctrl in wrappers if len(ctrl) == 1
           and _name(ctrl[0]) == "fieldBegin" and ctrl[0].get("type") in _STATIC}
    if ids:
        for ctrl in wrappers:
            if len(ctrl) == 1 and ((_name(ctrl[0]) == "fieldBegin" and ctrl[0].get("id") in ids)
                                   or (_name(ctrl[0]) == "fieldEnd" and ctrl[0].get("beginIDRef") in ids)):
                ctrl.getparent().remove(ctrl)


def flatten(root):
    """Keep cached display text, styles and positions. Drop all actions and parameters."""
    counts = {}
    for begin, end in list(_pairs(root)):
        kind = begin[0].get("type")
        counts[kind] = counts.get(kind, 0) + 1
        begin.getparent().remove(begin)
        end.getparent().remove(end)
    return counts

"""XML-aware test helpers for SVG export assertions.

The original SVG tests grepped serialized output (``"#ff0000" in svg``),
which would pass spuriously when the expected substring appeared in any
attribute on any element. These helpers parse the SVG and let tests
assert on the structure: which `<path>` has which fill, which `<g>` is the
layer, etc.

All helpers strip the SVG namespace from tags so ``elem.tag == "path"``
works without juggling ``{http://www.w3.org/2000/svg}path``.
"""

from __future__ import annotations

import re
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import fromstring


SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
_NS_TAG_RE = re.compile(r"^\{[^}]+\}")


def _strip_ns(tag: str) -> str:
    return _NS_TAG_RE.sub("", tag)


def parse_svg(svg_str: str) -> Element:
    """Parse an SVG string and return the root <svg> element.

    Uses defusedxml to refuse external-entity / billion-laughs attacks even
    in tests, so the tests don't need to special-case malformed input.
    """
    return fromstring(svg_str)


def tag(elem: Element) -> str:
    """Return the element's local tag (namespace stripped)."""
    return _strip_ns(elem.tag)


def find_all(root: Element, name: str) -> list[Element]:
    """Find every descendant whose local tag equals ``name``.

    Recursive, namespace-agnostic. Use this instead of ``root.findall(...)``
    to avoid having to know the namespace prefix.
    """
    out: list[Element] = []
    for elem in root.iter():
        if tag(elem) == name:
            out.append(elem)
    return out


def find_first(root: Element, name: str) -> Element | None:
    """Return the first descendant whose local tag equals ``name``, or None."""
    for elem in root.iter():
        if tag(elem) == name:
            return elem
    return None


def find_by_id(root: Element, id_value: str) -> Element | None:
    """Return the first descendant with ``id="<id_value>"``, or None."""
    for elem in root.iter():
        if elem.get("id") == id_value:
            return elem
    return None


def get_paths(root: Element) -> list[Element]:
    """All <path> elements in the document."""
    return find_all(root, "path")


def get_layers(root: Element) -> list[Element]:
    """Return the layer <g> elements.

    The exporter wraps everything in a root <g> for the Y-flip transform;
    layers are its direct children. We identify them as <g> elements that
    are direct children of that root group.
    """
    # The first <g> child of <svg> is the Y-flip wrapper.
    direct_g_children = [child for child in root if tag(child) == "g"]
    if not direct_g_children:
        return []
    root_g = direct_g_children[0]
    return [child for child in root_g if tag(child) == "g"]


def assert_attr(elem: Element, name: str, expected: str) -> None:
    """Assert ``elem`` has attribute ``name`` equal to ``expected``."""
    actual = elem.get(name)
    assert actual == expected, (
        f"<{tag(elem)} id={elem.get('id')!r}>: "
        f"expected {name}={expected!r}, got {actual!r}"
    )


def assert_no_attr(elem: Element, name: str) -> None:
    """Assert ``elem`` does NOT have attribute ``name`` set."""
    actual = elem.get(name)
    assert actual is None, (
        f"<{tag(elem)} id={elem.get('id')!r}>: "
        f"expected no {name}, got {actual!r}"
    )


def assert_path_fill(elem: Element, expected_hex: str) -> None:
    """Assert a <path>'s fill attribute equals the expected hex color."""
    assert tag(elem) == "path", f"expected <path>, got <{tag(elem)}>"
    assert_attr(elem, "fill", expected_hex)


def assert_path_stroke(elem: Element, expected_hex: str) -> None:
    """Assert a <path>'s stroke attribute equals the expected hex color."""
    assert tag(elem) == "path", f"expected <path>, got <{tag(elem)}>"
    assert_attr(elem, "stroke", expected_hex)

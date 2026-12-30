"""Bound untrusted template XML before libxml2 builds the editable document."""
import lxml.etree as etree

from ..backend.extraction import validate_xml


def parse_xml(data):
    validate_xml(data)
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True,
                             huge_tree=False, recover=False)
    return etree.fromstring(data, parser)

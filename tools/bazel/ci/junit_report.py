"""Read JUnit reports without accepting DTDs or entity declarations."""
# ElementTree builds the result. Only the DTD-rejecting Expat parser reads bytes.
from xml.etree import ElementTree  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
from xml.parsers import expat  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml


def _reject_doctype(name, system_id, public_id, has_internal_subset):
    raise ValueError("JUnit reports must not contain a DOCTYPE")


def _qualified(name):
    # Expat supplies namespace URI + separator + local name.
    return "{" + name if "}" in name else name


def parse_report(path):
    builder = ElementTree.TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = _reject_doctype
    parser.StartElementHandler = lambda tag, attrs: builder.start(
        _qualified(tag), {_qualified(key): value for key, value in attrs.items()})
    parser.EndElementHandler = lambda tag: builder.end(_qualified(tag))
    parser.CharacterDataHandler = builder.data
    try:
        with open(path, "rb") as stream:
            parser.ParseFile(stream)
    except expat.ExpatError as error:
        raise ElementTree.ParseError(str(error)) from error
    return ElementTree.ElementTree(builder.close())

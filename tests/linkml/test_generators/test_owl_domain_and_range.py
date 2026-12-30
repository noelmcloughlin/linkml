"""gen-owl states the domain and the range of a property when ``add_domain_and_range_axioms`` is set.

By default the class that uses a slot is stated only in the restrictions of that class. With the
option the property has a ``rdfs:domain``, which is the class or the union of the classes that use
the slot, and a ``rdfs:range``. The rest of the output does not change.
"""

import pytest
from click.testing import CliRunner
from rdflib import OWL, RDF, RDFS, XSD, BNode, Graph, URIRef
from rdflib.collection import Collection

from linkml.generators.owlgen import OwlSchemaGenerator, cli

EX = "https://example.org/m/"
LINKML = "https://w3id.org/linkml/"

SCHEMA = """
id: https://example.org/m
name: m
prefixes:
  ex: https://example.org/m/
  linkml: https://w3id.org/linkml/
  owl: http://www.w3.org/2002/07/owl#
  schema: http://schema.org/
imports: [linkml:types]
default_prefix: ex
default_range: string
slots:
  declared: {domain: Thing, range: integer}
  shared: {range: Customer}
  inherited: {range: integer}
  mixed_in: {}
  refined: {}
  related_to: {}
  measure: {}
  amount: {is_a: measure, range: integer}
  kind: {}
  noted: {}
  unused: {}
  remark: {implements: [owl:AnnotationProperty]}
classes:
  Thing:
    slots: [inherited, remark, kind]
    attributes:
      seen_by: {range: Thing}
      number: {}
  Tracked:
    mixin: true
    slots: [mixed_in]
  Customer:
    is_a: Thing
    mixins: [Tracked]
    slots: [shared, related_to, measure, noted]
    slot_usage:
      related_to: {range: Thing}
    attributes:
      code: {pattern: "^C[0-9]+$"}
      size: {range: integer}
      label: {slot_uri: schema:name}
      homepage: {range: uri}
  Order:
    is_a: Thing
    mixins: [Tracked]
    slots: [declared, shared, inherited, refined, amount]
    slot_usage:
      refined: {range: decimal, required: true}
      kind: {range: State}
      seen_by: {range: Customer}
      number: {range: OrderNumber}
    attributes:
      size: {range: Size}
      placed_by: {range: Customer}
      state: {range: State}
      title: {slot_uri: schema:name}
      payer:
        any_of: [{range: Customer}, {range: Order}]
        range: Thing
  LargeOrder:
    is_a: Order
    slot_usage:
      placed_by: {required: true}
  Size: {}
  Visit:
    slot_usage:
      noted: {range: integer, required: true}
types:
  OrderNumber: {typeof: string, pattern: "^O[0-9]+$"}
enums:
  State:
    permissible_values: {open: {}, closed: {}}
"""

VACUOUS = {"skip_vacuous_local_range_axioms": True, "skip_vacuous_min_zero_cardinality_axioms": True}


def _graph(schema: str = SCHEMA, **kwargs) -> Graph:
    """The generated ontology, parsed back from Turtle, with the option on unless *kwargs* say otherwise."""
    kwargs = {"type_objects": False, "metaclasses": False, "add_domain_and_range_axioms": True, **kwargs}
    return Graph().parse(data=OwlSchemaGenerator(schema, **kwargs).serialize(), format="turtle")


def _names(graph: Graph, prop: str, predicate: URIRef) -> set[str]:
    """The names that the one domain or range of *prop* stands for: its own, or those in its union."""
    nodes = list(graph.objects(URIRef(EX + prop) if ":" not in prop else URIRef(prop), predicate))
    if not nodes:
        return set()
    assert len(nodes) == 1, "several domains or ranges mean their intersection"
    # an enum has a union of its own, of its permissible values
    members = Collection(graph, graph.value(nodes[0], OWL.unionOf)) if isinstance(nodes[0], BNode) else nodes
    return {str(m).removeprefix(EX).replace(str(XSD), "xsd:") for m in members}


@pytest.mark.parametrize(
    "prop,domain,range_",
    [
        pytest.param("placed_by", {"Order"}, {"Customer"}, id="attribute with a class range"),
        pytest.param("state", {"Order"}, {"State"}, id="attribute with an enum range"),
        pytest.param("code", {"Customer"}, {"xsd:string"}, id="the default range, without the pattern"),
        pytest.param("payer", {"Order"}, {"Customer", "Order"}, id="a choice of classes"),
        pytest.param("homepage", {"Customer"}, set(), id="an IRI type has no datatype"),
        pytest.param("size", {"Customer", "Order"}, set(), id="attributes of one name and two kinds"),
        pytest.param("refined", {"Order"}, {"xsd:decimal"}, id="range from slot_usage"),
        pytest.param("shared", {"Customer", "Order"}, {"Customer"}, id="two classes"),
        pytest.param(
            "noted",
            {"Customer", "Visit"},
            {"xsd:string", "xsd:integer"},
            id="a class that refines a slot without having it",
        ),
        pytest.param("inherited", {"Thing"}, {"xsd:integer"}, id="a class that inherits the slot is left out"),
        pytest.param("mixed_in", {"Tracked"}, {"xsd:string"}, id="mixin"),
        pytest.param("declared", {"Thing"}, {"xsd:integer"}, id="a declared domain is kept"),
        pytest.param("seen_by", {"Thing"}, {"Thing"}, id="a subclass narrows the class"),
        pytest.param("number", {"Thing"}, {"xsd:string"}, id="a subclass narrows the type"),
        pytest.param("kind", {"Thing"}, set(), id="a subclass has another kind of range"),
        pytest.param("related_to", {"Customer"}, set(), id="a data property has no class range"),
        pytest.param("amount", {"Order"}, {"xsd:integer"}, id="sub-property"),
        pytest.param(
            "measure",
            {"Customer", "Order"},
            {"xsd:string", "xsd:integer"},
            id="super-property includes its sub-property",
        ),
        pytest.param("unused", set(), set(), id="no class uses the slot"),
        pytest.param("remark", set(), set(), id="annotation property"),
    ],
)
def test_domain_and_range(prop, domain, range_):
    graph = _graph()
    assert _names(graph, prop, RDFS.domain) == domain
    assert _names(graph, prop, RDFS.range) == range_


def test_other_output_is_unchanged():
    """The option adds domains and ranges, and the unions they name, and takes nothing away."""
    before, after = _graph(add_domain_and_range_axioms=False), _graph()
    added = [t for t in after if not isinstance(t[0], BNode) and not isinstance(t[2], BNode) and t not in before]
    assert added and {p for _, p, _ in added} == {RDFS.domain, RDFS.range}
    assert not [t for t in before if not any(isinstance(node, BNode) for node in t) and t not in after]
    for kind in (OWL.Restriction, OWL.Class):
        assert len(list(before.subjects(RDF.type, kind))) == len(list(after.subjects(RDF.type, kind)))


def test_domain_remains_when_the_class_has_no_restriction():
    """An optional multivalued slot leaves no restriction once vacuous axioms are skipped."""
    schema = SCHEMA.replace("  unused: {}", "  tags: {range: string, multivalued: true}")
    schema = schema.replace("slots: [inherited, remark, kind]", "slots: [inherited, remark, kind, tags]")
    graph = _graph(schema, **VACUOUS)
    assert not list(graph.subjects(OWL.onProperty, URIRef(EX + "tags")))
    assert _names(graph, "tags", RDFS.domain) == {"Thing"}


def test_slots_with_one_iri():
    """Without native URIs, slots with one ``slot_uri`` are one property, also when one class has both."""
    schema = SCHEMA.replace("      homepage:", "      rank: {slot_uri: schema:name, range: integer}\n      homepage:")
    graph = _graph(schema, use_native_uris=False)
    assert _names(graph, "http://schema.org/name", RDFS.domain) == {"Customer", "Order"}
    assert _names(graph, "http://schema.org/name", RDFS.range) == {"xsd:string", "xsd:integer"}


def test_mixins_as_expressions():
    """The domain of a mixin's slot is what the axioms of the mixin are about."""
    graph = _graph(mixins_as_expressions=True)
    domain = graph.value(URIRef(EX + "mixed_in"), RDFS.domain)
    assert graph.value(domain, OWL.onProperty) == URIRef(LINKML + "mixins")
    assert graph.value(domain, OWL.someValuesFrom) == URIRef(EX + "Tracked")


def test_type_objects():
    """With ``type_objects`` a type is a class, so a range can hold types and classes."""
    graph = _graph(type_objects=True)
    assert _names(graph, "code", RDFS.range) == {LINKML + "String"}
    assert _names(graph, "size", RDFS.range) == {LINKML + "Integer", "Size"}


def test_imported_slot_without_merged_imports(tmp_path):
    """The ontology of the imported schema states the domain of its slots, so this one does not."""
    header = "prefixes: {linkml: 'https://w3id.org/linkml/', ex: 'https://example.org/m/'}\ndefault_prefix: ex\n"
    base = f"id: https://example.org/base\nname: base\n{header}imports: [linkml:types]\n"
    (tmp_path / "base.yaml").write_text(base + "slots: {name: {range: string}}\nclasses: {Base: {slots: [name]}}\n")
    main = f"id: https://example.org/main\nname: main\n{header}imports: [base]\n"
    (tmp_path / "main.yaml").write_text(main + "slots: {size: {range: Base}}\nclasses: {Main: {slots: [name, size]}}\n")
    graph = _graph(str(tmp_path / "main.yaml"), mergeimports=False)
    assert _names(graph, "name", RDFS.domain) == set()
    assert _names(graph, "size", RDFS.domain) == {"Main"}
    merged = _graph(str(tmp_path / "main.yaml"))
    assert _names(merged, "name", RDFS.domain) == {"Base", "Main"}


@pytest.mark.parametrize("args,expected", [([], set()), (["--add-domain-and-range-axioms"], {"Order"})])
def test_cli(tmp_path, args, expected):
    """The option is off by default."""
    path = tmp_path / "m.yaml"
    path.write_text(SCHEMA)
    result = CliRunner().invoke(cli, [*args, str(path)], catch_exceptions=False)
    assert result.exit_code == 0
    assert _names(Graph().parse(data=result.stdout, format="turtle"), "placed_by", RDFS.domain) == expected

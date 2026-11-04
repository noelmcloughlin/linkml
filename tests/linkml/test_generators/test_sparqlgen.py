from textwrap import dedent

import pytest
from click.testing import CliRunner
from rdflib import Dataset, URIRef
from rdflib.plugins.sparql import prepareQuery

from linkml.generators.sparqlgen import SparqlGenerator, cli
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import yaml_dumper


def test_sparqlgen(kitchen_sink_path):
    """Generate SPARQL queries for the kitchen sink schema."""
    gen = SparqlGenerator(kitchen_sink_path)
    sparql = gen.serialize()
    # TODO: add more checks
    assert "?subject rdf:type ks:Person" in sparql


def test_sparqlgen_does_not_mutate_input_schemaview(kitchen_sink_path):
    """
    The generator must leave a caller-supplied schema as it found it.

    Regression for #3770: sparqlgen moved ``attributes`` into ``slots`` on the shared schema. A later
    generator that reused the same schema object then found the attributes missing. The generator now reads
    the caller's schema with no copy in between, so this compares all of it.

    Two fields are filled in first, because this generator is not what writes them. Reading a view sets
    ``domain_of``, and the base generator sets ``metamodel_version``.
    """
    sv = SchemaView(kitchen_sink_path)
    for class_name in sv.all_classes():
        sv.class_induced_slots(class_name)
    sv.schema.metamodel_version = "0.0.0"
    before = yaml_dumper.dumps(sv.schema)

    gen = SparqlGenerator(sv.schema)
    gen.serialize()

    assert gen.schema is sv.schema, "the generator must read the caller's schema for this test to be meaningful"
    assert any(c.attributes for c in sv.all_classes().values()), "fixture must have attributes to be meaningful"
    assert yaml_dumper.dumps(sv.schema) == before


def test_sparqlgen_path_and_object_inputs_match(kitchen_sink_path):
    """
    Path and pre-parsed-object inputs must produce identical output.

    Regression for #3770: the base ``__post_init__`` rebuilt the SchemaView after ``materialize_schema``
    ran, so path inputs silently dropped the prefixes it had added, yielding SPARQL that referenced
    undeclared prefixes.
    """
    from_path = SparqlGenerator(kitchen_sink_path).serialize()
    from_object = SparqlGenerator(SchemaView(kitchen_sink_path).schema).serialize()
    assert from_path == from_object
    assert "PREFIX rdf:" in from_path


_SPARQLGEN_IMPORTED_BASE = dedent(
    """\
    id: https://example.org/base
    name: base
    prefixes:
      linkml: https://w3id.org/linkml/
      ex: https://example.org/
    default_prefix: ex
    default_range: string
    imports:
      - linkml:types
    classes:
      Thing:
        attributes:
          id:
            identifier: true
          name:
            required: true
    """
)

_SPARQLGEN_IMPORT_ONLY_MAIN = dedent(
    """\
    id: https://example.org/main
    name: main
    prefixes:
      linkml: https://w3id.org/linkml/
      ex: https://example.org/
    default_prefix: ex
    imports:
      - linkml:types
      - ./base
    """
)


def _write_import_only_fixture(tmp_path):
    schemas_dir = tmp_path / "schemas"
    schemas_dir.mkdir()
    (schemas_dir / "base.yaml").write_text(_SPARQLGEN_IMPORTED_BASE)
    main = schemas_dir / "main.yaml"
    main.write_text(_SPARQLGEN_IMPORT_ONLY_MAIN)
    return main


def test_sparqlgen_emits_queries_for_imported_classes(tmp_path):
    """
    A root schema that only ``imports:`` other modules must still produce queries for the imported
    classes when ``mergeimports`` is enabled (the default).

    Regression for #3636: ``SparqlGenerator`` built its queries only from the root ``schema.classes``,
    which holds no imported classes, and left the output directory empty.
    """
    main = _write_import_only_fixture(tmp_path)
    out_dir = tmp_path / "out"

    gen = SparqlGenerator(str(main), mergeimports=True)
    gen.serialize(directory=str(out_dir))

    rq_files = sorted(p.name for p in out_dir.glob("*.rq"))
    assert rq_files, "expected gen-sparql to emit .rq files for imported classes"
    assert "CHECK_permitted_Thing.rq" in rq_files
    assert any(name.startswith("CHECK_required_Thing_") for name in rq_files)

    permitted = (out_dir / "CHECK_permitted_Thing.rq").read_text()
    assert "?s rdf:type ex:Thing" in permitted


def test_sparqlgen_no_mergeimports_skips_imported_classes(tmp_path):
    """
    With ``--no-mergeimports``, the generator should use only the classes declared in the root schema.

    The root schema of the import-only fixture declares no classes, so no ``.rq`` files should be written.
    """
    main = _write_import_only_fixture(tmp_path)
    out_dir = tmp_path / "out"

    gen = SparqlGenerator(str(main), mergeimports=False)
    gen.serialize(directory=str(out_dir))

    assert list(out_dir.glob("*.rq")) == []


_SPARQLGEN_BASE_WITH_OWN_PREFIX = dedent(
    """\
    id: https://example.org/base
    name: base
    prefixes:
      linkml: https://w3id.org/linkml/
      b: https://example.org/b/
    default_prefix: b
    default_range: string
    imports:
      - linkml:types
    classes:
      Thing:
        slots:
          - kind
        attributes:
          id:
            identifier: true
          name:
            required: true
      Part: {}
      SubPart:
        is_a: Part
    slots:
      kind: {}
    """
)

_SPARQLGEN_MAIN_WITH_OWN_PREFIX = dedent(
    """\
    id: https://example.org/main
    name: main
    prefixes:
      linkml: https://w3id.org/linkml/
      m: https://example.org/m/
    default_prefix: m
    default_range: string
    imports:
      - linkml:types
      - ./base
    classes:
      Child:
        is_a: Thing
        slot_usage:
          kind:
            required: true
        attributes:
          part:
            range: Part
      Solo:
        attributes:
          name: {}
    """
)

# The classes declared in the main schema, with the queries each one should get.
_MAIN_SCHEMA_QUERIES = {
    "CHECK_permitted_Child",
    "CHECK_required_Child_id",
    "CHECK_required_Child_kind",
    "CHECK_required_Child_name",
    "CHECK_object_range_Child_part",
    "CHECK_permitted_Solo",
}


def _write_schemas(tmp_path, base=_SPARQLGEN_BASE_WITH_OWN_PREFIX, main=_SPARQLGEN_MAIN_WITH_OWN_PREFIX):
    schemas_dir = tmp_path / "schemas"
    schemas_dir.mkdir()
    (schemas_dir / "base.yaml").write_text(base)
    (schemas_dir / "main.yaml").write_text(main)
    return schemas_dir / "main.yaml", schemas_dir / "base.yaml"


def _statements(query: str) -> list[str]:
    """Return the lines of a query, without its prefixes and the comments that name the next class."""
    return [line for line in query.split("\n") if line.strip() and not line.startswith(("PREFIX", "##"))]


def test_sparqlgen_cli_no_mergeimports_writes_only_the_schemas_own_classes(tmp_path):
    """``--no-mergeimports`` on the command line leaves out the classes of imported schemas."""
    main, _ = _write_schemas(tmp_path)
    out_dir = tmp_path / "out"

    result = CliRunner().invoke(cli, ["--no-mergeimports", "-d", str(out_dir), str(main)])

    assert result.exit_code == 0, result.output
    assert {path.stem for path in out_dir.glob("*.rq")} == _MAIN_SCHEMA_QUERIES


def test_sparqlgen_cli_prints_the_queries_only_without_a_directory(tmp_path):
    """The queries go to standard output unless a directory is given for them."""
    main, _ = _write_schemas(tmp_path)

    printed = CliRunner().invoke(cli, [str(main)])
    written = CliRunner().invoke(cli, ["-d", str(tmp_path / "out"), str(main)])

    assert printed.exit_code == 0, printed.output
    assert "# @CHECK permitted_Child" in printed.output
    assert written.exit_code == 0, written.output
    assert written.output == ""


def test_sparqlgen_mergeimports_adds_the_imported_classes(tmp_path):
    """Merging imports writes the same queries for the schema's own classes, and more for the imported ones."""
    main, _ = _write_schemas(tmp_path)

    merged = SparqlGenerator(str(main), mergeimports=True).queries
    not_merged = SparqlGenerator(str(main), mergeimports=False).queries

    assert set(not_merged) == _MAIN_SCHEMA_QUERIES
    assert "CHECK_permitted_Thing" in merged
    assert {name: merged[name] for name in not_merged} == not_merged


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_slots_keep_the_uri_of_the_schema_that_defines_them(tmp_path, mergeimports):
    """
    A slot takes the default prefix of the schema that defines it, whichever schema is given to the generator.

    ``Child`` inherits ``id`` and ``name`` as attributes of an imported class, and ``kind`` as an imported slot
    that its own schema refines with a ``slot_usage``.
    """
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=mergeimports).queries

    permitted = queries["CHECK_permitted_Child"]
    for uri in ("m:part", "b:kind", "b:id", "b:name"):
        assert f"{uri}," in permitted
    assert "VALUES ?predicate { b:name }" in queries["CHECK_required_Child_name"]
    assert "VALUES ?predicate { b:kind }" in queries["CHECK_required_Child_kind"]
    object_range = queries["CHECK_object_range_Child_part"]
    assert "VALUES ?predicate { m:part  }" in object_range
    assert "b:Part" in object_range and "b:SubPart" in object_range


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_attributes_with_the_same_name_stay_separate(tmp_path, mergeimports):
    """
    Two classes may each declare an attribute with the same name, and each keeps its own.

    ``Solo.name`` is optional and belongs to the main schema, while ``Thing.name`` is required and belongs to the
    imported one.
    """
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=mergeimports).queries

    assert "m:name," in queries["CHECK_permitted_Solo"]
    assert "b:name" not in queries["CHECK_permitted_Solo"]
    assert "CHECK_required_Solo_name" not in queries
    assert "CHECK_required_Child_name" in queries


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_slot_uri_follows_the_order_of_induced_slot(tmp_path, mergeimports):
    """
    A slot's URI comes from the definition that ``SchemaView.induced_slot`` would choose.

    A ``slot_uri`` set by a ``slot_usage`` comes first. An attribute of the class comes before the same attribute on
    an ancestor, and an attribute comes before a schema-level slot with the same name.
    """
    base = dedent(
        """\
        id: https://example.org/base
        name: base
        prefixes:
          linkml: https://w3id.org/linkml/
          b: https://example.org/b/
        default_prefix: b
        default_range: string
        imports:
          - linkml:types
        classes:
          Parent:
            attributes:
              redeclared: {}
              renamed: {}
        slots:
          shadowed: {}
        """
    )
    main_schema = dedent(
        """\
        id: https://example.org/main
        name: main
        prefixes:
          linkml: https://w3id.org/linkml/
          m: https://example.org/m/
        default_prefix: m
        default_range: string
        imports:
          - linkml:types
          - ./base
        classes:
          Child:
            is_a: Parent
            slot_usage:
              renamed:
                slot_uri: m:new_name
            attributes:
              redeclared: {}
              shadowed: {}
        """
    )
    main, _ = _write_schemas(tmp_path, base=base, main=main_schema)

    permitted = SparqlGenerator(str(main), mergeimports=mergeimports).queries["CHECK_permitted_Child"]

    for uri in ("m:new_name", "m:redeclared", "m:shadowed"):
        assert f"{uri}," in permitted
    for uri in ("b:renamed", "b:redeclared", "b:shadowed"):
        assert uri not in permitted


def test_sparqlgen_imported_class_gets_the_same_queries_from_either_schema(tmp_path):
    """The queries for a class are the same from a merged run and from a run over its own schema."""
    main, base = _write_schemas(tmp_path)

    merged = SparqlGenerator(str(main), mergeimports=True).queries
    alone = SparqlGenerator(str(base), mergeimports=False).queries

    assert "CHECK_required_Thing_name" in alone
    for name, query in alone.items():
        assert _statements(merged[name]) == _statements(query), name


def test_sparqlgen_no_mergeimports_queries_run_on_their_own(tmp_path):
    """Each query declares every prefix it uses, including those of imported schemas that get no queries."""
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=False).queries

    assert queries
    for query in queries.values():
        prepareQuery(query)


_TERMS_SCHEMA_HEAD = dedent(
    """\
    id: https://example.org/main
    name: main
    default_range: string
    """
)


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        pytest.param(
            """\
            prefixes:
              linkml: https://w3id.org/linkml/
            imports:
              - linkml:types
            classes:
              A:
                attributes:
                  x:
                    required: true
            """,
            ["<https://example.org/main/A>", "<https://example.org/main/x>"],
            id="no-default-prefix",
        ),
        pytest.param(
            """\
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/
            default_prefix: ex
            imports:
              - linkml:types
            classes:
              A:
                class_uri: https://schema.org/Thing
                attributes:
                  x:
                    slot_uri: https://schema.org/name
                    required: true
            """,
            ["<https://schema.org/Thing>", "<https://schema.org/name>"],
            id="uris-declared-in-full",
        ),
        pytest.param(
            """\
            prefixes:
              ex: https://example.org/
            default_prefix: ex
            types:
              string:
                base: str
                uri: xsd:string
            classes:
              A:
                attributes:
                  x:
                    required: true
            """,
            ["PREFIX linkml: <https://w3id.org/linkml/>", "ex:A", "ex:x"],
            id="no-linkml-prefix-declared",
        ),
        pytest.param(
            """\
            default_curi_maps:
              - semweb_context
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/
            default_prefix: ex
            imports:
              - linkml:types
            classes:
              A:
                class_uri: rdfs:Resource
                attributes:
                  x:
                    slot_uri: dcterms:title
                    required: true
            """,
            ["<http://www.w3.org/2000/01/rdf-schema#Resource>", "<http://purl.org/dc/terms/title>"],
            id="prefixes-from-default-curi-maps",
        ),
        pytest.param(
            """\
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/
            default_prefix: ex
            imports:
              - linkml:types
            classes:
              A:
                class_uri: ex:a/b
                attributes:
                  x:
                    slot_uri: ex:/c
                    required: true
            """,
            ["<https://example.org/a/b>", "<https://example.org//c>"],
            id="local-names-sparql-refuses",
        ),
        pytest.param(
            """\
            prefixes:
              linkml: https://w3id.org/linkml/
              sdo: http://schema.org/
            default_prefix: sdo
            imports:
              - linkml:types
            classes:
              A:
                class_uri: schema:Thing
                attributes:
                  x:
                    required: true
            """,
            ["PREFIX sdo: <http://schema.org/>", "<http://schema.org/Thing>", "sdo:x"],
            id="two-names-for-one-iri",
        ),
    ],
)
def test_sparqlgen_writes_terms_that_parse(tmp_path, schema, expected):
    """Every query parses, and each class or slot URI is written as a term that keeps its meaning."""
    path = tmp_path / "main.yaml"
    path.write_text(_TERMS_SCHEMA_HEAD + dedent(schema))

    gen = SparqlGenerator(str(path))

    assert gen.queries
    for query in gen.queries.values():
        prepareQuery(query)
    for text in expected:
        assert text in gen.sparql


def test_sparqlgen_full_iri_term_judges_data_correctly(tmp_path):
    """A class and slot declared as full IRIs are the ones the queries look for in the data."""
    path = tmp_path / "main.yaml"
    path.write_text(
        _TERMS_SCHEMA_HEAD
        + dedent(
            """\
            prefixes:
              linkml: https://w3id.org/linkml/
            imports:
              - linkml:types
            classes:
              A:
                class_uri: https://schema.org/Thing
                attributes:
                  x:
                    slot_uri: https://schema.org/name
                    required: true
            """
        )
    )
    queries = SparqlGenerator(str(path)).queries

    def violations(turtle):
        dataset = Dataset()
        dataset.graph(URIRef("https://example.org/graph")).parse(
            data="@prefix s: <https://schema.org/> .\n@prefix e: <https://example.org/> .\n" + turtle,
            format="turtle",
        )
        return {name for name, query in queries.items() if list(dataset.query(query))}

    assert not violations('e:a a s:Thing ; s:name "a" .')
    assert violations('e:a a s:Thing ; e:other "a" .') == {"CHECK_permitted_A", "CHECK_required_A_x"}


def test_sparqlgen_no_mergeimports_queries_judge_data_correctly(tmp_path):
    """Data that uses the imported slots conforms, and the same data under the main schema's prefix does not."""
    main, _ = _write_schemas(tmp_path)
    queries = SparqlGenerator(str(main), mergeimports=False).queries

    def violations(turtle):
        dataset = Dataset()
        dataset.graph(URIRef("https://example.org/graph")).parse(
            data="@prefix b: <https://example.org/b/> .\n@prefix m: <https://example.org/m/> .\n" + turtle,
            format="turtle",
        )
        return {name for name, query in queries.items() if list(dataset.query(query))}

    assert not violations('m:c a m:Child ; b:id "c" ; b:name "Child" ; b:kind "k" ; m:part m:p .\nm:p a b:SubPart .')
    assert violations('m:c a m:Child ; m:id "c" ; m:name "Child" ; m:kind "k" .') == {
        "CHECK_permitted_Child",
        "CHECK_required_Child_id",
        "CHECK_required_Child_kind",
        "CHECK_required_Child_name",
    }


_PREFIXES_FOR_DATA = "@prefix b: <https://example.org/b/> .\n@prefix m: <https://example.org/m/> .\n"


@pytest.mark.parametrize(
    ("named_graph", "expected"),
    [
        ("<https://example.org/graph>", {"CHECK_permitted_Child", "CHECK_required_Child_kind"}),
        ("<https://example.org/other>", set()),
    ],
)
def test_sparqlgen_named_graphs_limit_every_check(tmp_path, named_graph, expected):
    """Each check reports what is in a named graph it was given, and nothing from any other graph."""
    main, _ = _write_schemas(tmp_path)
    queries = SparqlGenerator(str(main), named_graphs=[named_graph]).queries
    dataset = Dataset()
    dataset.graph(URIRef("https://example.org/graph")).parse(
        data=_PREFIXES_FOR_DATA + 'm:c a m:Child ; b:id "c" ; b:name "Child" ; m:other "x" .',
        format="turtle",
    )

    assert {name for name, query in queries.items() if list(dataset.query(query))} == expected


def test_sparqlgen_prefix_declared_by_the_given_schema_is_kept(tmp_path):
    """
    The schema given to the generator keeps the meaning of its own prefixes, and imported prefixes are all declared.

    ``title`` is also the name of a schema field, which must not hide a prefix with that name.
    """
    base = _SPARQLGEN_BASE_WITH_OWN_PREFIX.replace(
        "  b: https://example.org/b/\n",
        "  b: https://example.org/b/\n  m: https://example.org/other/\n  title: https://example.org/title/\n",
    )
    main, _ = _write_schemas(tmp_path, base=base)

    sparql = SparqlGenerator(str(main), mergeimports=False).serialize()

    assert "PREFIX m: <https://example.org/m/>" in sparql
    assert "https://example.org/other/" not in sparql
    assert "PREFIX title: <https://example.org/title/>" in sparql


@pytest.mark.parametrize(
    ("prefixes", "class_uri", "expected"),
    [
        pytest.param(
            {"a": "https://example.org/main/", "b": "https://example.org/main/"},
            "b:Thing",
            "https://example.org/main/Thing",
            id="second-name-for-an-iri",
        ),
        pytest.param(
            {"b": "https://example.org/main/"},
            "b:things/Thing",
            "https://example.org/main/things/Thing",
            id="local-name-sparql-refuses",
        ),
    ],
)
def test_sparqlgen_import_does_not_change_the_prefix_of_the_schema(tmp_path, prefixes, class_uri, expected):
    """When an import gives a prefix another IRI, a class of the schema keeps the IRI its own schema declares."""
    schema = "id: https://example.org/{name}\nname: {name}\n"
    (tmp_path / "base.yaml").write_text(
        schema.format(name="base") + "prefixes:\n  b: https://example.org/base/\ndefault_prefix: b\n"
    )
    (tmp_path / "main.yaml").write_text(
        schema.format(name="main")
        + "imports:\n  - ./base\nprefixes:\n"
        + "".join(f"  {name}: {iri}\n" for name, iri in prefixes.items())
        + f"default_prefix: b\nclasses:\n  A:\n    class_uri: {class_uri}\n"
    )
    query = SparqlGenerator(str(tmp_path / "main.yaml")).queries["CHECK_permitted_A"]

    def reported(class_iri):
        dataset = Dataset()
        dataset.graph(URIRef("https://example.org/graph")).parse(
            data=f'<https://example.org/1> a <{class_iri}> ; <https://example.org/other> "x" .', format="turtle"
        )
        return len(list(dataset.query(query)))

    assert reported(expected) == 1
    assert reported(expected.replace("/main/", "/base/")) == 0


@pytest.mark.parametrize("names", [("r", "rdf"), ("rdf", "r"), ("r",)])
def test_sparqlgen_keeps_the_rdf_prefix_when_a_schema_gives_its_iri_another_name(names):
    """The queries use ``rdf`` and ``linkml`` themselves, so another name for the same IRI does not replace them."""
    schema = "id: https://example.org/main\nname: main\ndefault_prefix: ex\nprefixes:\n  ex: https://example.org/\n"
    schema += "".join(f"  {name}: http://www.w3.org/1999/02/22-rdf-syntax-ns#\n" for name in names)
    schema += "  l: https://w3id.org/linkml/\n"
    schema += "classes:\n  A:\n    attributes:\n      x:\n        slot_uri: r:value\n        required: true\n"

    queries = SparqlGenerator(schema).queries

    assert set(queries) == {"CHECK_permitted_A", "CHECK_required_A_x"}
    for query in queries.values():
        prepareQuery(query)


def test_sparqlgen_warns_when_two_schemas_give_one_prefix_different_iris(tmp_path, caplog):
    """A prefix with two IRIs is named in a warning, and a prefix that agrees across schemas is not."""
    base = _SPARQLGEN_BASE_WITH_OWN_PREFIX.replace(
        "  b: https://example.org/b/\n",
        "  b: https://example.org/b/\n  m: https://example.org/other/\n",
    )
    main, _ = _write_schemas(tmp_path, base=base)

    with caplog.at_level("WARNING", logger="linkml.generators.sparqlgen"):
        SparqlGenerator(str(main))

    messages = [record.getMessage() for record in caplog.records if record.name == "linkml.generators.sparqlgen"]
    assert len(messages) == 1
    assert messages[0].startswith(
        "Prefix m is https://example.org/other/ in schema base, but the queries use https://example.org/m/."
    )

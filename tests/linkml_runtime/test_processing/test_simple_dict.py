"""Tests for normalizing a dictionary to the SimpleDict form, ``key: value``.

The input can also hold an entry in the longer form, ``key: {slot: value}``.
"""

import pytest
import yaml

from linkml_runtime.processing.referencevalidator import ReferenceValidator, Report
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
id: https://example.org/films
name: films
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  Catalogue:
    tree_root: true
    attributes:
      years:
        range: FilmYear
        multivalued: true
        inlined: true
      leads:
        range: FilmLead
        multivalued: true
        inlined: true
      lengths:
        range: FilmLength
        multivalued: true
        inlined: true
      directors:
        range: FilmDirector
        multivalued: true
        inlined: true
  FilmYear:
    attributes:
      name:
        key: true
      release year:
        range: integer
  FilmLead:
    attributes:
      name:
        key: true
      lead actor:
        range: Actor
        inlined: true
  Actor:
    attributes:
      name:
      born:
        range: integer
  FilmLength:
    attributes:
      film name:
        key: true
      length:
        range: Length
        inlined: true
  Length:
    attributes:
      length:
        range: integer
      unit:
  FilmDirector:
    attributes:
      name:
        key: true
      director:
        range: Director
  Director:
    attributes:
      name:
        identifier: true
"""


@pytest.fixture(scope="module")
def normalizer() -> ReferenceValidator:
    """Return a normalizer for the schema above."""
    return ReferenceValidator(SchemaView(SCHEMA))


@pytest.mark.parametrize(
    "data, expected",
    [
        pytest.param(
            "years: {Sons of the Desert: 1933, Way Out West: {release_year: 1937}}",
            "years: {Sons of the Desert: 1933, Way Out West: 1937}",
            id="both forms",
        ),
        pytest.param(
            "years: {Way Out West: {release_year: 1937}, Sons of the Desert: 1933}",
            "years: {Way Out West: 1937, Sons of the Desert: 1933}",
            id="both forms, longer form first",
        ),
        pytest.param(
            "years: {Way Out West: {name: Way Out West, release_year: 1937}}",
            "years: {Way Out West: 1937}",
            id="longer form that repeats the key",
        ),
        pytest.param(
            "leads: {Way Out West: {name: Stan Laurel}}",
            "leads: {Way Out West: {name: Stan Laurel}}",
            id="object",
        ),
        pytest.param(
            "leads: {Way Out West: {lead_actor: {name: Stan Laurel}}}",
            "leads: {Way Out West: {name: Stan Laurel}}",
            id="object in the longer form",
        ),
        pytest.param(
            "leads: {Way Out West: {name: Way Out West, lead_actor: {name: Stan Laurel}}}",
            "leads: {Way Out West: {name: Stan Laurel}}",
            id="object in the longer form that repeats the key",
        ),
        pytest.param(
            "leads: {Way Out West: {name: Stan Laurel, born: 1890}, Saps at Sea: {lead_actor: {name: Oliver Hardy}}}",
            "leads: {Way Out West: {name: Stan Laurel, born: 1890}, Saps at Sea: {name: Oliver Hardy}}",
            id="objects in both forms",
        ),
        pytest.param(
            "lengths: {Way Out West: {length: 64, unit: min}, Saps at Sea: {length: 57}}",
            "lengths: {Way Out West: {length: 64, unit: min}, Saps at Sea: {length: 57}}",
            id="object with a slot of the same name",
        ),
        pytest.param(
            "lengths: {Way Out West: {film_name: Way Out West, length: {length: 64, unit: min}}}",
            "lengths: {Way Out West: {length: 64, unit: min}}",
            id="object with a slot of the same name, in the longer form",
        ),
        pytest.param(
            "directors: {Way Out West: {director: James W. Horne}, Saps at Sea: Gordon Douglas}",
            "directors: {Way Out West: James W. Horne, Saps at Sea: Gordon Douglas}",
            id="reference in both forms",
        ),
    ],
)
def test_every_entry_keeps_its_value(normalizer: ReferenceValidator, data: str, expected: str) -> None:
    """Each entry keeps its place and its value, and valid data gives no error."""
    report = Report()

    output = normalizer.normalize(yaml.safe_load(data), report=report)

    # The dumped text also shows a change in the order of the entries
    assert yaml.safe_dump(output, sort_keys=False) == yaml.safe_dump(yaml.safe_load(expected), sort_keys=False)
    assert report.errors() == []

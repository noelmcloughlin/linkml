"""Tests for the ``linkml-normalize`` command."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from linkml_runtime.processing.referencevalidator import cli

SCHEMA = """
id: https://example.org/test
name: test
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  Thing:
    tree_root: true
    attributes:
      price:
        range: decimal
"""


@pytest.mark.parametrize("price", ["9.99", '"9.99"'])
def test_writes_decimal_as_number(tmp_path: Path, price: str) -> None:
    """A decimal is written as a plain number, whether the input has it as a number or as text."""
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(SCHEMA)
    data_path = tmp_path / "data.yaml"
    data_path.write_text(f"price: {price}\n")
    output_path = tmp_path / "output.yaml"

    with pytest.warns(FutureWarning, match="linkml-normalize is deprecated"):
        result = CliRunner().invoke(cli, ["-s", str(schema_path), "-o", str(output_path), str(data_path)])

    assert result.exit_code == 0
    assert output_path.read_text() == "price: 9.99\n"

import pytest

from brownie.project import flattener


@pytest.mark.parametrize("identifier", ["MIT", "Apache-2.0", "GPL-3.0-only", None])
def test_license_from_primary_source(tmp_path, identifier):
    contracts = tmp_path / "contracts"
    contracts.mkdir()
    source = contracts / "Example.sol"
    header = f"// SPDX-License-Identifier: {identifier}\n" if identifier else ""
    source.write_text(header + "pragma solidity ^0.8.0;\ncontract Example {}\n")

    result = flattener.Flattener(str(source), "Example", {}, {})

    assert result.license == (identifier or "NONE")


def test_license_comes_from_primary_source_with_imports(tmp_path):
    contracts = tmp_path / "contracts"
    contracts.mkdir()
    dependency = contracts / "Dependency.sol"
    dependency.write_text("// SPDX-License-Identifier: MIT\ncontract Dependency {}\n")
    source = contracts / "Example.sol"
    source.write_text(
        '// SPDX-License-Identifier: Apache-2.0\nimport "./Dependency.sol";\n'
        "contract Example is Dependency {}\n"
    )

    result = flattener.Flattener(str(source), "Example", {}, {})

    assert result.license == "Apache-2.0"

"""A body left with comments only keeps a block (codport/gsc/ast.py _render_body)."""

from codport.gsc import ast
from codport.gsc.parser import parse


def _tree(src):
    r = parse(src)
    return getattr(r, "tree", None) or getattr(r, "script", None) or r.ast


def test_a_removed_call_that_was_an_ifs_whole_body_leaves_an_empty_block():
    # zombie_coast built as a multiplayer map: `if ( x )` followed by `}` -- "syntax error, unexpected }".
    tree = _tree("f()\n{\n\tif ( a == false )\n\t\tmissing_call();\n\telse\n\t\tother();\n\twait 1;\n}\n")
    for n in tree.walk():
        if isinstance(n, ast.Call) and n.name == "missing_call":
            n.unresolved = "no script has it"
            n.unresolved_consequence = "removed"
    text = tree.render()
    assert "if ( a == false )\n\t{\n\t\t// codport: removed missing_call()" in text
    assert "\telse\n\t\tother();" in text

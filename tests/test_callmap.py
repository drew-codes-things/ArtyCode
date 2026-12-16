import time

from arty_cli import repomap, tools


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def workspace_for(root):
    workspace = tools.Workspace(root)
    workspace.repo_map = repomap.RepoMap(root, root.parent / f"{root.name}-cache")
    return workspace


def ask(workspace, name, **arguments):
    return tools.run(name, arguments, workspace)


def shop(tmp_path):
    write(tmp_path, "shop/pricing.py", "def tax_for(amount):\n    return amount * 0.2\n")
    write(tmp_path, "shop/cart.py",
          "from shop.pricing import tax_for\n\n\nclass Cart:\n    def total(self):\n        return self.subtotal() + tax_for(1)\n\n"
          "    def subtotal(self):\n        return 1\n\n\ndef checkout(cart):\n    return cart.total()\n")
    write(tmp_path, "shop/web.py", "from shop.cart import checkout\n\n\ndef handle_request(cart):\n    return checkout(cart)\n")
    write(tmp_path, "tests/test_web.py", "from shop.web import handle_request\n\n\ndef test_request():\n    assert handle_request(1)\n")
    return workspace_for(tmp_path)


def test_both_tools_are_registered_with_descriptions():
    names = {definition["function"]["name"] for definition in tools.DEFINITIONS}
    assert {"impact", "search_code"} <= names
    assert {"impact", "search_code"} <= set(tools.HANDLERS)


def test_impact_lists_direct_callers_with_file_and_line(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="tax_for", depth=1)
    assert "shop/pricing.py:1" in answer
    assert "shop/cart.py:6" in answer and "Cart.total" in answer
    assert "handle_request" not in answer


def test_impact_follows_callers_to_the_requested_depth(tmp_path):
    workspace = shop(tmp_path)
    shallow = ask(workspace, "impact", target="tax_for", depth=1)
    deep = ask(workspace, "impact", target="tax_for", depth=3)
    assert "checkout" not in shallow
    assert "checkout" in deep and "handle_request" in deep


def test_impact_flags_the_tests_that_reach_a_symbol(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="tax_for", depth=1)
    assert "Tests that reach it" in answer
    assert "tests/test_web.py" in answer and "test_request" in answer


def test_impact_says_when_no_test_reaches_a_symbol(tmp_path):
    write(tmp_path, "lonely.py", "def alone():\n    pass\n\n\ndef user():\n    alone()\n")
    answer = ask(workspace_for(tmp_path), "impact", target="alone")
    assert "No test reaches it" in answer


def test_impact_accepts_a_file_and_line(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="shop/pricing.py:2", depth=1)
    assert "tax_for" in answer and "shop/cart.py:6" in answer


def test_impact_accepts_a_method_by_its_qualified_name(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="Cart.subtotal", depth=1)
    assert "shop/cart.py:6" in answer and "Cart.total" in answer


def test_impact_on_a_file_summarises_every_definition_used_elsewhere(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="shop/cart.py")
    assert "checkout" in answer and "shop/web.py:5" in answer


def test_impact_says_so_when_the_symbol_is_unknown(tmp_path):
    answer = ask(shop(tmp_path), "impact", target="no_such_function")
    assert "No definition" in answer


def test_same_name_in_two_places_is_marked_approximate(tmp_path):
    write(tmp_path, "a.py", "def run():\n    pass\n")
    write(tmp_path, "b.py", "def run():\n    pass\n")
    write(tmp_path, "c.py", "import a\n\n\ndef main():\n    run()\n")
    answer = ask(workspace_for(tmp_path), "impact", target="a.py:1")
    assert "approximate" in answer.lower()
    assert "2 definitions named run" in answer


def test_a_call_resolved_by_an_import_is_not_called_ambiguous(tmp_path):
    write(tmp_path, "a.py", "def run():\n    pass\n")
    write(tmp_path, "b.py", "def run():\n    pass\n")
    write(tmp_path, "c.py", "from a import run\n\n\ndef main():\n    run()\n")
    write(tmp_path, "d.py", "from b import run\n\n\ndef other():\n    run()\n")
    workspace = workspace_for(tmp_path)
    answer = ask(workspace, "impact", target="a.py:1", depth=1)
    assert "c.py:5" in answer and "d.py" not in answer


def test_dynamic_calls_in_the_project_are_called_out(tmp_path):
    write(tmp_path, "plugins.py", "def load(name):\n    return getattr(__import__(name), 'start')()\n")
    write(tmp_path, "core.py", "def start():\n    pass\n\n\ndef boot():\n    start()\n")
    answer = ask(workspace_for(tmp_path), "impact", target="start")
    assert "approximate" in answer.lower() and "dynamic" in answer.lower()


def test_a_function_used_as_a_value_is_listed_as_a_reference(tmp_path):
    write(tmp_path, "handlers.py", "def on_save():\n    pass\n\n\nHANDLERS = {'save': on_save}\n")
    answer = ask(workspace_for(tmp_path), "impact", target="on_save")
    assert "handlers.py:5" in answer and "reference" in answer.lower()


def test_javascript_callers_are_found_and_marked_approximate(tmp_path):
    write(tmp_path, "lib.js", "export function render() {}\n")
    write(tmp_path, "app.js", "import { render } from './lib.js';\nexport function start() {\n  render();\n}\n")
    answer = ask(workspace_for(tmp_path), "impact", target="render")
    assert "app.js:3" in answer and "start" in answer
    assert "approximate" in answer.lower()


def test_unchanged_files_are_not_parsed_again(tmp_path, monkeypatch):
    workspace = shop(tmp_path)
    ask(workspace, "impact", target="tax_for")
    parsed = []
    original = repomap.facts_in
    monkeypatch.setattr(repomap, "facts_in", lambda path, text, *rest: parsed.append(path.name) or original(path, text, *rest))
    write(tmp_path, "shop/web.py", "from shop.cart import checkout\n\n\ndef handle_request(cart):\n    return checkout(cart)\n\n\ndef extra():\n    pass\n")
    answer = ask(workspace_for(tmp_path), "impact", target="tax_for", depth=3)
    assert parsed == ["web.py"]
    assert "handle_request" in answer


def test_a_deleted_file_drops_out_of_the_answer(tmp_path):
    workspace = shop(tmp_path)
    ask(workspace, "impact", target="tax_for")
    (tmp_path / "shop/cart.py").unlink()
    answer = ask(workspace_for(tmp_path), "impact", target="tax_for")
    assert "shop/pricing.py:1" in answer and "shop/cart.py" not in answer


def test_ignored_and_secret_files_are_never_indexed_or_shown(tmp_path):
    write(tmp_path, ".gitignore", "generated/\n*.secret.py\n")
    write(tmp_path, "core.py", "def start():\n    pass\n")
    write(tmp_path, "generated/gen.py", "from core import start\n\n\ndef gen():\n    start()\n")
    write(tmp_path, "keys.secret.py", "from core import start\n\n\ndef leak():\n    start()\n")
    workspace = workspace_for(tmp_path)
    answer = ask(workspace, "impact", target="start")
    assert "gen.py" not in answer and "keys.secret.py" not in answer
    found = ask(workspace, "search_code", query="start")
    assert "generated/gen.py" not in found and "keys.secret.py" not in found and "core.py:1" in found


def test_secret_named_files_are_not_searched(tmp_path):
    write(tmp_path, "app.py", "def start():\n    pass\n")
    write(tmp_path, ".env", "API_TOKEN=hunter2start\n")
    write(tmp_path, "id_rsa", "hunter2start\n")
    write(tmp_path, "certs/server.pem", "hunter2start\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="hunter2start")
    assert "app.py:1" in answer
    assert ".env" not in answer and "id_rsa" not in answer and "server.pem" not in answer
    assert "API_TOKEN" not in answer


def test_search_code_finds_exact_identifiers_and_lines(tmp_path):
    answer = ask(shop(tmp_path), "search_code", query="tax_for")
    assert "shop/pricing.py:1" in answer and "shop/cart.py:6" in answer
    assert "Exact" in answer


def test_search_code_accepts_a_regular_expression(tmp_path):
    answer = ask(shop(tmp_path), "search_code", query=r"def (sub|tax)\w+")
    assert "shop/pricing.py:1" in answer and "shop/cart.py:8" in answer


def test_search_code_finds_by_meaning_when_no_exact_word_matches(tmp_path):
    write(tmp_path, "billing.py", "def emailInvoiceToCustomer(order):\n    pass\n\n\ndef parse_config_file(path):\n    pass\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="send the invoice by email")
    assert "billing.py:1" in answer and "emailInvoiceToCustomer" in answer
    assert "parse_config_file" not in answer


def test_search_code_names_the_meaning_method_it_used(tmp_path):
    write(tmp_path, "billing.py", "def emailInvoiceToCustomer(order):\n    pass\n")
    answer = ask(workspace_for(tmp_path), "search_code", query="invoice email")
    assert "lexical" in answer.lower()


def test_meaning_matching_splits_snake_and_camel_case(tmp_path):
    write(tmp_path, "a.py", "def load_user_settings():\n    pass\n")
    write(tmp_path, "b.py", "def renderChartAxis():\n    pass\n")
    workspace = workspace_for(tmp_path)
    assert "a.py:1" in ask(workspace, "search_code", query="user settings loading")
    assert "b.py:1" in ask(workspace, "search_code", query="axis of a chart")


def test_meaning_matching_uses_docstrings_of_the_searched_project(tmp_path):
    write(tmp_path, "m.py", 'def go(x):\n    """Reconcile ledger entries against bank statements."""\n    return x\n')
    answer = ask(workspace_for(tmp_path), "search_code", query="bank reconciliation")
    assert "m.py:1" in answer


def test_search_code_results_are_capped(tmp_path):
    write(tmp_path, "many.py", "".join(f"def widget_{number}():\n    return {number}\n" for number in range(300)))
    answer = ask(workspace_for(tmp_path), "search_code", query="widget")
    assert answer.count("many.py:") <= 60
    assert "more" in answer


def test_search_code_refuses_a_folder_outside_the_workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    write(root, "a.py", "def start():\n    pass\n")
    write(tmp_path, "outside/b.py", "def start():\n    pass\n")
    answer = ask(workspace_for(root), "search_code", query="start", path="../outside")
    assert answer.startswith("Error") and "outside" in answer


def test_search_code_can_be_limited_to_a_folder_and_glob(tmp_path):
    shop(tmp_path)
    answer = ask(workspace_for(tmp_path), "search_code", query="tax_for", path="shop", glob="pricing.py")
    assert "shop/pricing.py" in answer and "shop/cart.py" not in answer


def test_search_code_with_nothing_found_says_so(tmp_path):
    write(tmp_path, "a.py", "def start():\n    pass\n")
    assert "No matches" in ask(workspace_for(tmp_path), "search_code", query="zzzqqq")


def test_search_code_with_an_empty_query_is_an_error(tmp_path):
    answer = ask(workspace_for(tmp_path), "search_code", query="  ")
    assert answer.startswith("Error") and "query" in answer


def test_a_slow_first_build_stops_at_its_budget_and_continues_next_time(tmp_path, monkeypatch):
    for number in range(30):
        write(tmp_path, f"m{number:02}.py", f"def f{number}():\n    pass\n")
    monkeypatch.setattr(repomap, "BUILD_SECONDS", 0.0)
    first = ask(workspace_for(tmp_path), "impact", target="f1")
    assert "partly built" in first
    monkeypatch.setattr(repomap, "BUILD_SECONDS", 60.0)
    second = ask(workspace_for(tmp_path), "impact", target="f1")
    assert "partly built" not in second and "m01.py:1" in second


def test_impact_works_without_a_repo_map(tmp_path):
    write(tmp_path, "a.py", "def start():\n    pass\n\n\ndef boot():\n    start()\n")
    answer = ask(tools.Workspace(tmp_path), "impact", target="start")
    assert "a.py:6" in answer


def test_self_calls_resolve_to_their_own_class_even_when_another_class_shares_the_name(tmp_path):
    write(tmp_path, "shapes.py",
          "class Square:\n    def area(self):\n        return 1\n\n    def double(self):\n        return self.area() * 2\n\n\n"
          "class Circle:\n    def area(self):\n        return 3\n\n    def triple(self):\n        return self.area() * 3\n")
    answer = ask(workspace_for(tmp_path), "impact", target="Square.area", depth=1)
    assert "Square.double" in answer and "Circle.triple" not in answer
    assert "[ambiguous" not in answer and "[likely]" not in answer


def test_a_receiver_named_after_a_class_picks_that_class(tmp_path):
    write(tmp_path, "models.py", "class Invoice:\n    def send(self):\n        pass\n\n\nclass Letter:\n    def send(self):\n        pass\n")
    write(tmp_path, "use.py", "def finish(invoice):\n    invoice.send()\n\n\ndef post(thing):\n    thing.send()\n")
    answer = ask(workspace_for(tmp_path), "impact", target="Invoice.send", depth=1)
    assert "use.py:2 finish  [likely]" in answer
    assert "use.py:6 post  [ambiguous: 2 candidates]" in answer


def test_a_constructor_call_counts_as_a_caller_of_init(tmp_path):
    write(tmp_path, "m.py", "class Thing:\n    def __init__(self):\n        pass\n\n\ndef build():\n    return Thing()\n")
    assert "m.py:7 build" in ask(workspace_for(tmp_path), "impact", target="Thing.__init__", depth=1)


def test_the_new_tools_are_read_only_and_known_to_the_agent():
    from arty_cli import agent, claims, permissions
    for name in ("search_code", "impact"):
        assert name in permissions.READING_TOOLS and name in agent.EXPLORE_TOOLS and name in claims.SEARCH_TOOLS
    assert "search_code" in permissions.PATH_TOOLS
    assert agent.step_label("impact") and agent.step_target("impact", {"target": "tax_for"}) == "tax_for"


def test_a_tree_of_thousands_of_files_builds_within_the_budget(tmp_path):
    for folder in range(60):
        for number in range(50):
            write(tmp_path, f"p{folder}/m{number}.py", f"def f_{folder}_{number}():\n    return f_{folder}_{(number + 1) % 50}()\n")
    started = time.monotonic()
    answer = ask(workspace_for(tmp_path), "impact", target="f_3_4", depth=1)
    assert "p3/m3.py" in answer
    assert time.monotonic() - started < repomap.BUILD_SECONDS + 5


def test_a_link_to_a_file_outside_the_project_is_not_indexed(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    write(root, "a.py", "def start():\n    pass\n")
    outside = write(tmp_path, "elsewhere/secret_plan.py", "def hidden_launch():\n    pass\n")
    (root / "linked.py").symlink_to(outside)
    workspace = workspace_for(root)
    assert "No definition" in ask(workspace, "impact", target="hidden_launch")
    assert "hidden_launch" not in ask(workspace, "search_code", query="launch")


def test_odd_queries_do_not_break_the_exact_search(tmp_path):
    write(tmp_path, "a.py", "def start():\n    start(\n")
    workspace = workspace_for(tmp_path)
    assert "a.py:2" in ask(workspace, "search_code", query="start(")
    assert not ask(workspace, "search_code", query="(((").startswith("Error")


def test_impact_without_a_depth_uses_the_default(tmp_path):
    write(tmp_path, "a.py", "def start():\n    pass\n\n\ndef boot():\n    start()\n")
    assert "a.py:6" in tools.run("impact", {"target": "start", "depth": None}, workspace_for(tmp_path))


def test_the_code_tools_are_offered_only_to_projects_big_enough_to_need_them(tmp_path):
    from arty_cli import offering
    for number in range(offering.MIN_SOURCE_FILES_FOR_CODE_TOOLS - 1):
        write(tmp_path, f"m{number}.py", "x = 1\n")
    assert not set(offering.CODE_TOOLS) & offering.wanted_tools(tmp_path)
    write(tmp_path, "one_more.py", "x = 1\n")
    assert set(offering.CODE_TOOLS) <= offering.wanted_tools(tmp_path)
    names = {definition["function"]["name"] for definition in offering.kept(tools.DEFINITIONS, set())}
    assert not set(offering.CODE_TOOLS) & names

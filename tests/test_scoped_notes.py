import pytest

from arty_cli import conversation
from tests.scripted import ScriptedBrain, project, session_for


@pytest.fixture
def tree(project):
    (project / "ARTY.md").write_text("Root rule.\n")
    for name in ("api", "web"):
        (project / name).mkdir()
        (project / name / "ARTY.md").write_text(f"{name.upper()} rule.\n")
        (project / name / "main.txt").write_text("hello\n")
    return project


def notes_sent(client, prompt_number=-1):
    return [str(message["content"]) for message in client.prompts[prompt_number]
            if message["role"] == "user" and str(message["content"]).startswith(conversation.SCOPED_LEAD)]


def conversation_text(session):
    return "\n".join(str(message.get("content")) for message in session.messages)


def test_the_root_rules_are_in_the_first_request_and_nested_ones_are_not(tree):
    client = ScriptedBrain(["Hi."])
    session_for(tree, client).ask("hello")
    system = client.prompts[0][0]["content"]
    assert "Root rule." in system and "API rule." not in system and "WEB rule." not in system


def test_working_on_a_file_in_a_folder_brings_that_folders_rules_before_the_next_step(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done."])
    session_for(tree, client).ask("look at the api")
    [sent] = notes_sent(client)
    assert "API rule." in sent and "WEB rule." not in sent
    assert notes_sent(client, 0) == []


def test_a_sibling_folders_rules_stay_out_of_the_conversation(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.ask("look at the api")
    assert "WEB rule." not in conversation_text(session)


def test_both_siblings_apply_once_each_when_both_are_touched(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], [("read_file", {"path": "web/main.txt"})],
                            [("read_file", {"path": "api/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.ask("compare them")
    text = conversation_text(session)
    assert text.count("API rule.") == 1 and text.count("WEB rule.") == 1


def test_a_new_file_in_a_folder_counts_as_working_there(tree):
    client = ScriptedBrain([[("write_file", {"path": "web/new.txt", "content": "x\n"})], "Done."])
    session = session_for(tree, client)
    session.ask("add a file")
    assert "WEB rule." in conversation_text(session)


def test_an_attached_file_brings_its_folders_rules_with_the_first_step(tree):
    client = ScriptedBrain([[("read_file", {"path": "ARTY.md"})], "Done."])
    session = session_for(tree, client)
    session.ask("explain @api/main.txt")
    assert "API rule." in conversation_text(session)


def test_an_untrusted_project_loads_no_nested_rules(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.project_trusted = False
    session.ask("look at the api")
    assert "API rule." not in conversation_text(session)


def test_a_nested_rule_is_there_once_after_the_conversation_is_resumed(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done.", [("read_file", {"path": "api/main.txt"})],
                            "Done again."])
    first = session_for(tree, client)
    first.ask("look at the api")
    again = session_for(tree, client, saved=first.saved)
    assert [path.name for path in again.scoped_active] == ["ARTY.md"]
    again.ask("and again")
    assert conversation_text(again).count("API rule.") == 1


def test_clearing_the_conversation_forgets_the_nested_rules_until_the_folder_is_touched_again(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.ask("look at the api")
    assert session.scoped_active
    session.clear()
    assert session.scoped_active == [] and session.touched == set()


def test_the_memory_command_lists_root_and_nested_files_with_where_each_applies(tree):
    client = ScriptedBrain([[("read_file", {"path": "api/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.personal = tree.parent / "personal"
    session.ask("look at the api")
    session.command("/memory")
    shown = session.terminal.err.getvalue()
    assert str(tree / "ARTY.md") in shown and "for the whole project" in shown
    assert str(tree / "api" / "ARTY.md") in shown and "for files under api/" in shown
    assert str(tree / "web" / "ARTY.md") not in shown


def test_the_context_command_lists_the_active_rule_files(tree):
    client = ScriptedBrain([[("read_file", {"path": "web/main.txt"})], "Done."])
    session = session_for(tree, client)
    session.personal = tree.parent / "personal"
    session.ask("look at the web")
    session.command("/context")
    shown = session.terminal.err.getvalue()
    assert "Rule files active:" in shown and str(tree / "web" / "ARTY.md") in shown
    assert str(tree / "api" / "ARTY.md") not in shown

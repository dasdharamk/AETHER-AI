"""Typed commands for explicitly managing personal memories."""

from core.intent import confirms_exit
from core.controller import confirm, output as print, prompt as input
from memory.store import CATEGORIES, PAGE_SIZE, Memory, MemoryStore, validate_memory

MEMORY_COMMANDS = {"/remember", "/recall", "/memories", "/forget"}


def _show(memories: list[Memory]) -> None:
    if not memories:
        print("No matching memories.")
    for memory in memories:
        print(f"#{memory.id} [{memory.category}] {memory.text}")


def _positive_number(text: str) -> int | None:
    text = text.removeprefix("#")
    if len(text) <= 18 and text.isdecimal() and (number := int(text)) > 0:
        return number
    return None


def handle_memory_command(store: MemoryStore, verb: str, argument: str, language: str) -> bool:
    """Handle a memory command and return whether a memory was deleted."""
    if verb == "/remember":
        if not argument:
            argument = input("What should AETHER remember? (Leave blank to cancel.) ").strip()
            if not argument:
                return False
        prefix, separator, content = argument.partition(":")
        category = prefix.strip().casefold()
        if not separator or category not in CATEGORIES:
            category, content = "fact", argument
        try:
            content = validate_memory(category, content)
        except ValueError as error:
            print(error)
            return False
        print(f"[{category}] {content}")
        if confirms_exit(confirm("Save this memory locally? [y/N] "), language):
            print(f"Saved memory #{store.remember(category, content)}.")
        else:
            print("Memory not saved.")
    elif verb == "/recall":
        if not argument:
            print("Use /recall <search terms or #ID>.")
            return False
        memory_id = _positive_number(argument)
        if memory_id is None:
            _show(store.search(argument))
        else:
            memory = store.get(memory_id)
            _show([memory] if memory else [])
    elif verb == "/memories":
        page = _positive_number(argument) if argument else 1
        if page is None or page > (2**63 - 1) // PAGE_SIZE:
            print("Use /memories [page number].")
            return False
        _show(store.list_page(page))
    else:
        memory_id = _positive_number(argument)
        if memory_id is None:
            print("Use /forget <ID>. Use /memories to find an ID.")
            return False
        memory = store.get(memory_id)
        if memory is None:
            print("No memory with that ID.")
            return False
        _show([memory])
        if confirms_exit(confirm(f"Delete memory #{memory_id}? [y/N] "), language):
            deleted = store.forget(memory_id)
            print(f"Deleted memory #{memory_id}." if deleted else "Memory already deleted.")
            return deleted
        else:
            print("Deletion cancelled.")
    return False
